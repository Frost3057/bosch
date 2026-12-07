"""Build minute features and detect anomalous windows and VM sessions."""
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

import schemas
from agents.anomaly.detectors import consecutive, robust_z


def detect(events, instances):
    if events.empty:
        return schemas.empty_frame('windows'), schemas.empty_frame('anomalies')
    ev = events.copy()
    ev['win'] = ev.ts.dt.floor('min')
    ev['error'] = ev.tag.eq('error').astype(int)
    ev['4xx'] = ev.http_status.between(400, 499).fillna(False).astype(int)
    ev['5xx'] = ev.http_status.between(500, 599).fillna(False).astype(int)
    # A new template is one absent from the normal1 baseline for each source.
    baseline = set(ev.loc[ev.source.eq('normal1'), 'template_id'])
    first = ev.sort_values(['ts', 'line_no']).drop_duplicates(['source', 'template_id'])
    new_lines = set(first.loc[(first.source.eq('normal1')) | (~first.template_id.isin(baseline)), 'line_no'])
    ev['new'] = ev.line_no.isin(new_lines).astype(int)
    windows = ev.groupby(['source', 'service', 'win'], as_index=False).agg(
        n_events=('line_no','size'), n_errors=('error','sum'), n_4xx=('4xx','sum'), n_5xx=('5xx','sum'),
        p50_resp=('resp_time', lambda x: x.quantile(.5)), p95_resp=('resp_time', lambda x: x.quantile(.95)), n_new_templates=('new','sum'))
    windows = windows[schemas.WINDOWS.names]
    anomalies = []
    def emit(scope, detector, source, ts, score, related, service=None, instance_id=None,
             priority=None, severity=None):
        if related.empty: return
        if priority is None:
            priority = related.tag.map({'error': 3, 'warning': 2, 'info': 1}).fillna(1)
        ranked = related.assign(weight=priority)
        top = ranked.groupby('template_id').weight.sum().sort_values(ascending=False).head(3).index.tolist()
        lines = ranked.sort_values(['weight','line_no'], ascending=[False, True]).line_no.head(5).astype(int).tolist()
        anomalies.append(dict(anomaly_id=f'a{len(anomalies)+1:07d}', scope=scope, detector=detector, source=source, ts=ts,
            service=service, instance_id=instance_id, score=float(score),
            severity=severity or ('high' if score >= 8 else 'medium' if score >= 4 else 'low'),
            top_templates=[int(x) for x in top], evidence_line_nos=lines))

    for (source, service), group in windows.groupby(['source','service'], sort=True):
        group = group.sort_values('win').copy()
        # Include quiet minutes so volume drops are visible; no alert can cite a completely empty window.
        group = group.set_index('win').reindex(pd.date_range(group.win.min(), group.win.max(), freq='min'))
        for col in ('n_events','n_errors','n_4xx','n_5xx','n_new_templates'): group[col] = group[col].fillna(0)
        volume = robust_z(group.n_events)
        count_scores = pd.DataFrame({'volume': volume.abs(), 'errors': robust_z(group.n_errors),
                                     '5xx': robust_z(group.n_5xx)})
        z = count_scores.max(axis=1)
        # Response times are in seconds. A 10 ms floor prevents tiny changes in
        # low-variance windows from dominating the latency score.
        latency = robust_z(group.p95_resp, floor=0.01)
        candidates = []
        for detector, values in [('zscore', z), ('latency', latency)]:
            for ts in group.index[consecutive(values.gt(4))]: candidates.append((ts, detector, values.loc[ts]))
        for ts in group.index[group.n_new_templates.gt(0) & (source != 'normal1')]:
            candidates.append((ts, 'new_template', float(group.loc[ts, 'n_new_templates'])))
        service_events = ev[(ev.source == source) & (ev.service == service)]
        last = None
        for ts, detector, score in sorted(candidates, key=lambda item: (item[0], -item[2])):
            if last is not None and ts - last < pd.Timedelta(minutes=5): continue
            related = service_events[service_events.win.eq(ts)]
            if detector == 'new_template':
                related = related[related['new'].eq(1)]
                priority = None
            else:
                metric = 'latency' if detector == 'latency' else count_scores.loc[ts].idxmax()
                if metric == 'latency':
                    priority = related.resp_time.fillna(0)
                elif metric in ('errors', '5xx'):
                    priority = related['error' if metric == 'errors' else '5xx']
                else:
                    if volume.loc[ts] < 0:
                        # Cite recent service activity when the low-volume minute has few or no records.
                        related = service_events[service_events.win.between(ts - pd.Timedelta(minutes=5), ts)]
                    priority = related.ts.rank(method='dense')
            if related.empty: continue
            emit('window', detector, source, ts, score, related, service=service, priority=priority)
            last = ts
    if not instances.empty:
        def counts(value): return dict(value) if value is not None else {}
        # Feature vocabulary must be learned from normal1, not held-out sources.
        ids = sorted({int(k) for value in instances.loc[instances.source.eq('normal1'), 'template_counts'] for k in counts(value)})
        vectors = []
        for row in instances.itertuples():
            c = counts(row.template_counts)
            vectors.append([c.get(i, 0) for i in ids] + [row.duration_s, row.n_events, row.n_errors, int(row.has_create), int(row.has_spawn), int(row.has_delete)])
        x = np.log1p(np.asarray(vectors, dtype=float))
        train = instances.source.eq('normal1').to_numpy()
        if train.sum() >= 2:
            model = IsolationForest(random_state=0, contamination=0.05).fit(x[train])
            scores = -model.decision_function(x)
            medium, high = np.quantile(scores[train], [.975, .99])
            normal_counts = dict(zip(ids, np.expm1(np.median(x[train, :len(ids)], axis=0))))
            for pos in np.flatnonzero((scores > 0) & ~train):
                row = instances.iloc[pos]
                related = ev[(ev.source == row.source) & (ev.instance_id == row.instance_id)]
                observed = counts(row.template_counts)
                priority = related.template_id.map(
                    lambda tid: max(0, np.log1p(observed[tid]) - np.log1p(normal_counts.get(tid, 0))))
                severity = 'high' if scores[pos] >= high else 'medium' if scores[pos] >= medium else 'low'
                emit('instance', 'iforest', row.source, row.last_ts, scores[pos] * 100, related,
                     instance_id=row.instance_id, priority=priority, severity=severity)
    return windows, pd.DataFrame(anomalies, columns=schemas.ANOMALIES.names)


def run(state):
    events = pd.read_parquet(state['events_path'])
    instances = pd.read_parquet(state['instances_path'])
    windows, anomalies = detect(events, instances)
    out = Path(state['out_dir']); paths = {}
    for name, table in [('windows', windows), ('anomalies', anomalies)]:
        path = out / f'{name}.parquet'; schemas.write(table, name, path); paths[f'{name}_path'] = str(path)
    return {**paths, 'log': state.get('log', []) + [f'anomaly: {len(windows)} windows, {len(anomalies)} alerts']}
