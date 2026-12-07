"""Parse OpenStack logs into the shared Day 1 data contract."""
from collections import Counter
from pathlib import Path
import re

import pandas as pd
from drain3 import TemplateMiner
from drain3.template_miner_config import TemplateMinerConfig

import schemas
from agents.parser.formats import FIELD_PATTERNS, FORMATS, SOURCES, header_regex
from eval.score import load_labels


def classify(level, text):
    text = text.lower()
    tag = 'error' if level.upper() in ('ERROR', 'CRITICAL', 'FATAL') or re.search(r'exception|fail|timeout|refused|fatal', text) else 'warning' if level.upper() in ('WARN', 'WARNING') else 'info'
    patterns = {'create': r'\b(?:creat(?:e|ed|es|ing)|creation)\b', 'claim': r'\bclaim\w*\b', 'spawn': r'\bspawn\w*\b', 'delete': r'\b(?:delet(?:e|ed|es|ing)|deletion)\b'}
    lifecycle = next((name for name, pattern in patterns.items() if re.search(pattern, text)), None)
    return tag, lifecycle


def parse(input_dir):
    root = Path(input_dir)
    required = [root / name for name in SOURCES] + [root / 'anomaly_labels.txt']
    missing = [str(p) for p in required if not p.is_file()]
    if missing:
        raise FileNotFoundError('Missing required OpenStack input files: ' + ', '.join(missing))
    labels = load_labels(str(root / 'anomaly_labels.txt'))
    config = TemplateMinerConfig()
    config.load(str(Path(__file__).with_name('drain3.ini')))
    baseline_miner = TemplateMiner(config=config)
    novel_miners = {source: TemplateMiner(config=config) for source in ('normal2', 'abnormal')}
    template_ids = {}
    header = header_regex(FORMATS['OpenStack'])
    rows, template_stats = [], {}
    line_no = 0

    def add(record, source, number):
        text = record['Content']
        fields = {key: (match.group(1) if (match := pattern.search(text)) else None) for key, pattern in FIELD_PATTERNS.items() if key != 'http_request'}
        request_id = FIELD_PATTERNS['request_id'].search(record['ADDR'] + ' ' + text)
        fields['request_id'] = request_id.group(1) if request_id else None
        request = FIELD_PATTERNS['http_request'].search(text)
        if source == 'normal1':
            miner = baseline_miner
            result = miner.add_log_message(text)
            cluster_id = result['cluster_id']
            template = result['template_mined']
            key = ('normal1', cluster_id)
        else:
            cluster = baseline_miner.match(text, full_search_strategy='fallback')
            if cluster is not None:
                miner = baseline_miner
                cluster_id = cluster.cluster_id
                template = cluster.get_template()
                key = ('normal1', cluster_id)
            else:
                miner = novel_miners[source]
                result = miner.add_log_message(text)
                cluster_id = result['cluster_id']
                template = result['template_mined']
                key = (source, cluster_id)
        tid = template_ids.setdefault(key, len(template_ids) + 1)
        tag, lifecycle = classify(record['Level'], text)
        ts = pd.to_datetime(record['Date'] + ' ' + record['Time'], errors='coerce')
        if pd.isna(ts):
            raise ValueError(f'Invalid timestamp at line {number}: {record["Date"]} {record["Time"]}')
        path = request.group(2) if request else None
        if path:
            path = re.sub(r'[0-9a-fA-F]{8}-[0-9a-fA-F-]{27,}', '<ID>', path)
            path = re.sub(r'(?<=/)[0-9a-fA-F]{32}(?=/|\?|#|$)', '<ID>', path)
            path = re.sub(r'(?<=/)\d+(?=/|\?|$)', '<ID>', path)
        rows.append(dict(line_no=number, source=source, log_file=record['Logrecord'], ts=ts,
            service=record['Logrecord'].split('.log')[0].split('/')[-1], pid=int(record['Pid']), level=record['Level'], component=record['Component'],
            request_id=fields['request_id'], instance_id=fields['instance_id'], template_id=tid,
            params=[p.value for p in (miner.extract_parameters(template, text) or [])], tag=tag, lifecycle=lifecycle,
            http_method=request.group(1) if request else None, http_path=path,
            http_status=int(fields['http_status']) if fields['http_status'] else None,
            resp_time=float(fields['resp_time']) if fields['resp_time'] else None,
            is_failed_instance=fields['instance_id'] in labels))
        stat = template_stats.setdefault(tid, dict(count=0, first_seen=ts, tags=Counter(), lifecycles=Counter()))
        stat['count'] += 1
        stat['first_seen'] = min(stat['first_seen'], ts)
        stat['tags'][tag] += 1
        if lifecycle:
            stat['lifecycles'][lifecycle] += 1

    for name, source in SOURCES.items():
        current = None
        with (root / name).open(encoding='utf-8', errors='replace') as f:
            for raw in f:
                line_no += 1
                match = header.match(raw.rstrip('\r\n'))
                if match:
                    if current:
                        add(*current)
                    current = [match.groupdict(), source, line_no]
                elif current:
                    current[0]['Content'] += '\n' + raw.rstrip('\r\n')
                elif raw.strip():
                    raise ValueError(f'Unmatched first log line in {name} at global line {line_no}')
        if current:
            add(*current)
    events = pd.DataFrame(rows, columns=schemas.EVENTS.names)
    templates = []
    miners = {'normal1': baseline_miner, **novel_miners}
    for (source, cluster_id), tid in template_ids.items():
        cluster = miners[source].drain.id_to_cluster[cluster_id]
        stat = template_stats[tid]
        templates.append(dict(template_id=tid, template=cluster.get_template(), count=stat['count'], first_seen=stat['first_seen'],
            tag=next((t for t in ('error', 'warning', 'info') if stat['tags'][t]), 'info'),
            lifecycle=stat['lifecycles'].most_common(1)[0][0] if stat['lifecycles'] else None))
    instances = []
    for (source, iid), group in events.dropna(subset=['instance_id']).groupby(['source', 'instance_id'], sort=False):
        first, last = group.ts.min(), group.ts.max()
        instances.append(dict(instance_id=iid, source=source, first_ts=first, last_ts=last, duration_s=(last-first).total_seconds(),
            n_events=len(group), n_errors=int(group.tag.eq('error').sum()), has_create=group.lifecycle.eq('create').any(),
            has_spawn=group.lifecycle.eq('spawn').any(), has_delete=group.lifecycle.eq('delete').any(),
            template_counts=dict(Counter(group.template_id)), is_failed_instance=bool(group.is_failed_instance.any())))
    return events, pd.DataFrame(templates, columns=schemas.TEMPLATES.names), pd.DataFrame(instances, columns=schemas.INSTANCES.names)


def run(state):
    if state.get('dataset', 'OpenStack') != 'OpenStack':
        raise ValueError('Only OpenStack is supported on Day 1')
    out = Path(state['out_dir']); out.mkdir(parents=True, exist_ok=True)
    tables = parse(state['input_dir'])
    paths = {}
    for name, table in zip(('events', 'templates', 'instances'), tables):
        path = out / f'{name}.parquet'
        schemas.write(table, name, path)
        paths[f'{name}_path'] = str(path)
    return {**paths, 'log': state.get('log', []) + [f'parser: {len(tables[0])} events, {len(tables[1])} templates, {len(tables[2])} sessions']}
