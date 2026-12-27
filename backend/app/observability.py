"""JSON logs with CloudWatch Embedded Metric Format (no metrics agent needed)."""
import json
import logging
import sys
import time
import uuid

from flask import g, request

log = logging.getLogger("shellfinance")
if not log.handlers:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)


def emit(event, metrics=None, **fields):
    record = {"event": event, "Service": "api", **fields}
    if metrics:
        record["_aws"] = {
            "Timestamp": int(time.time() * 1000),
            "CloudWatchMetrics": [{
                "Namespace": "ShellFinance",
                "Dimensions": [["Service"]],
                "Metrics": [{"Name": name, "Unit": unit} for name, (_, unit) in metrics.items()],
            }],
        }
        record.update({name: value for name, (value, _) in metrics.items()})
    log.info(json.dumps(record))


def init_request_logging(app):
    @app.before_request
    def start():
        g.started = time.perf_counter()
        g.request_id = uuid.uuid4().hex

    @app.after_request
    def finish(response):
        elapsed = (time.perf_counter() - g.get("started", time.perf_counter())) * 1000
        emit(
            "request",
            {
                "Latency": (round(elapsed, 2), "Milliseconds"),
                "ServerError": (int(response.status_code >= 500), "Count"),
            },
            request_id=g.get("request_id"),
            method=request.method,
            route=request.url_rule.rule if request.url_rule else "unmatched",
            status=response.status_code,
        )
        response.headers["X-Request-ID"] = g.get("request_id", "")
        return response
