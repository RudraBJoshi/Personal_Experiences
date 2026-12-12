"""
app.py — FlatSat ground station Flask-SocketIO backend
=======================================================
Runs the WebSocket server that the frontend connects to.
Broadcasts telemetry, physics residuals, and intrusion alerts in real time.

Start with:  python -m server.app
Frontend:    open server/static/index.html  (or serve via Jekyll on port 4000)
"""

import threading
import time
import logging
from flask import Flask, render_template_string, send_from_directory
from flask_socketio import SocketIO, emit
import numpy as np
import os

log = logging.getLogger(__name__)

app = Flask(__name__, static_folder="static")
app.config["SECRET_KEY"] = "flatsat-hil-secret"
socketio = SocketIO(app, cors_allowed_origins="*", async_mode="threading")


# ── pipeline state (set by main.py before starting server) ────────────────────
_pipeline = None   # set via set_pipeline()


def set_pipeline(pipeline):
    """Inject the running pipeline so the server can read its state."""
    global _pipeline
    _pipeline = pipeline


# ── routes ─────────────────────────────────────────────────────────────────────
@app.route("/")
def index():
    return send_from_directory("static", "index.html")


@app.route("/health")
def health():
    return {"status": "ok", "pipeline": _pipeline is not None}


# ── WebSocket events ───────────────────────────────────────────────────────────
@socketio.on("connect")
def on_connect():
    log.info("Client connected")
    emit("status", {"message": "Connected to FlatSat ground station"})


@socketio.on("disconnect")
def on_disconnect():
    log.info("Client disconnected")


@socketio.on("set_attack_mode")
def on_set_attack_mode(data):
    """Frontend can switch attack mode via WebSocket."""
    mode = data.get("mode", "none")
    if _pipeline and hasattr(_pipeline, "injector"):
        _pipeline.injector.set_mode(mode)
        log.info(f"Attack mode set to: {mode}")
        emit("attack_mode_ack", {"mode": mode})


@socketio.on("reset")
def on_reset():
    if _pipeline:
        _pipeline.reset()
    emit("reset_ack", {})


# ── broadcast helpers (called from pipeline thread) ───────────────────────────
def broadcast_telemetry(pkt, physics_result, alert):
    """
    Push one frame of data to all connected clients.
    Called from the pipeline loop — safe across threads via socketio.emit.
    """
    socketio.emit("telemetry", {
        "ts"       : pkt.timestamp_ms,
        "q"        : [pkt.q_w, pkt.q_x, pkt.q_y, pkt.q_z],
        "gyro"     : [pkt.gyro_x, pkt.gyro_y, pkt.gyro_z],
        "mag"      : [pkt.mag_x,  pkt.mag_y,  pkt.mag_z],
    })

    if physics_result is not None:
        socketio.emit("physics", {
            "ts"           : physics_result.timestamp_ms,
            "predicted_q"  : physics_result.predicted_q.tolist(),
            "reported_q"   : physics_result.reported_q.tolist(),
            "residual_deg" : physics_result.residual_deg,
            "cusum_stat"   : alert.cusum_stat if alert else 0.0,
            "cusum_thresh" : alert.cusum_threshold if alert else 0.0,
        })

    if alert is not None and alert.triggered:
        socketio.emit("intrusion_alert", {
            "ts"         : alert.timestamp_ms,
            "residual"   : alert.residual_deg,
            "cusum_stat" : alert.cusum_stat,
            "latency_ms" : alert.latency_ms,
            "cusum"      : alert.cusum_triggered,
            "iforest"    : alert.iforest_triggered,
        })


def broadcast_stats(stats: dict):
    socketio.emit("stats", stats)


# ── server runner ──────────────────────────────────────────────────────────────
def run_server(host: str = "0.0.0.0", port: int = 5000, debug: bool = False):
    """Start the Flask-SocketIO server (blocking)."""
    log.info(f"Starting ground station server on {host}:{port}")
    socketio.run(app, host=host, port=port, debug=debug, use_reloader=False)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run_server(debug=True)
