"""Log formats keyed by dataset, plus the header regex builder (CONTEXT.md section 6)."""
import re

FORMATS = {
    "OpenStack": "<Logrecord> <Date> <Time> <Pid> <Level> <Component> [<ADDR>] <Content>",
    "HDFS": "<Date> <Time> <Pid> <Level> <Component>: <Content>",  # Day 2
    "BGL": "<Label> <Timestamp> <Date> <Node> <Time> <NodeRepeat> <Type> <Component> <Level> <Content>",  # Day 2
}

# Values extracted from the message content (OpenStack).
FIELD_PATTERNS = {
    "instance_id": re.compile(r"\[instance: ([0-9a-f-]{36})\]"),
    "request_id": re.compile(r"(req-[0-9a-f-]{36})"),
    "http_status": re.compile(r"status: (\d{3})"),
    "resp_time": re.compile(r"time: ([\d.]+)"),
    "http_request": re.compile(r'"(GET|POST|PUT|DELETE|PATCH|HEAD) (\S+) HTTP/[\d.]+"'),
}

SOURCES = {
    "openstack_normal1.log": "normal1",
    "openstack_normal2.log": "normal2",
    "openstack_abnormal.log": "abnormal",
}


def header_regex(fmt: str) -> re.Pattern:
    rx = ""
    for part in re.split(r"(<[^<>]+>)", fmt):
        if part.startswith("<"):
            rx += f"(?P<{part[1:-1]}>.*?)"
        else:
            rx += re.sub(r"(\\ )+", r"\\s+", re.escape(part))
    return re.compile("^" + rx + "$")
