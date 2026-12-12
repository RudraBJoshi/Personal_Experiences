"""
test_detector.py — Anomaly detector tests
"""
import numpy as np
from core.detector import CUSUMDetector, IForestDetector, AnomalyDetector
from core.attack_injector import AttackInjector
from core.physics import PhysicsEngine
from core.ekf import EKF
from testing_protocols.simulator import Simulator


def _clean_residuals(n=300, seed=0):
    sim    = Simulator(motion="spin_z", rate_hz=100, realtime=False, seed=seed)
    engine = PhysicsEngine()
    ekf    = EKF()
    res = []
    for pkt in sim.stream(max_packets=n):
        ekf.update(pkt)
        r = engine.update(pkt)
        if r.initialized:
            res.append(r.residual_deg)
    return res


def test_cusum_no_false_positives_on_clean():
    """CUSUM should not trigger on clean data after tuning."""
    print("test_cusum_no_false_positives_on_clean ... ", end="", flush=True)
    clean = _clean_residuals(300)
    cusum = CUSUMDetector()
    cusum.tune(clean, false_positive_budget=0.01)

    # run on fresh clean data
    clean2 = _clean_residuals(200, seed=99)
    triggers = sum(1 for r in clean2 if cusum.update(r)[1])
    fpr = triggers / len(clean2)
    assert fpr < 0.05, f"Too many FP on clean data: {fpr:.3f}"
    print(f"OK (FPR={fpr:.3f})")


def test_cusum_detects_freeze():
    print("test_cusum_detects_freeze ... ", end="", flush=True)
    clean = _clean_residuals(300)
    cusum = CUSUMDetector()
    tuning = cusum.tune(clean)

    sim      = Simulator(motion="spin_z", rate_hz=100, realtime=False, seed=10)
    engine   = PhysicsEngine()
    injector = AttackInjector()
    detected = False
    for i, pkt in enumerate(sim.stream(max_packets=400)):
        if i == 150: injector.set_mode("freeze")
        sp = injector.process(pkt)
        r = engine.update(sp)
        if r.initialized:
            _, hit = cusum.update(r.residual_deg)
            if hit and i >= 150:
                detected = True; break
    assert detected, "CUSUM failed to detect freeze attack"
    print("OK")


def test_cusum_detects_drift():
    print("test_cusum_detects_drift ... ", end="", flush=True)
    clean = _clean_residuals(300)
    cusum = CUSUMDetector()
    cusum.tune(clean)

    sim      = Simulator(motion="spin_z", rate_hz=100, realtime=False, seed=11)
    engine   = PhysicsEngine()
    injector = AttackInjector(drift_rate_deg_s=3.0)
    detected = False
    for i, pkt in enumerate(sim.stream(max_packets=500)):
        if i == 150: injector.set_mode("drift")
        sp = injector.process(pkt)
        r = engine.update(sp)
        if r.initialized:
            _, hit = cusum.update(r.residual_deg)
            if hit and i >= 150:
                detected = True; break
    assert detected, "CUSUM failed to detect drift attack"
    print("OK")


def test_cusum_detects_replay():
    print("test_cusum_detects_replay ... ", end="", flush=True)
    clean = _clean_residuals(300)
    cusum = CUSUMDetector()
    cusum.tune(clean)

    sim      = Simulator(motion="spin_z", rate_hz=100, realtime=False, seed=12)
    engine   = PhysicsEngine()
    injector = AttackInjector(replay_window=50)
    detected = False
    for i, pkt in enumerate(sim.stream(max_packets=500)):
        if i == 200: injector.set_mode("replay")
        sp = injector.process(pkt)
        r  = engine.update(sp)
        if r.initialized:
            _, hit = cusum.update(r.residual_deg)
            if hit and i >= 200:
                detected = True; break
    assert detected, "CUSUM failed to detect replay attack"
    print("OK")


def test_iforest_trains_and_predicts():
    print("test_iforest_trains_and_predicts ... ", end="", flush=True)
    clean = _clean_residuals(300)
    iforest = IForestDetector(contamination=0.01)
    iforest.train(clean)

    # clean data should mostly not trigger
    fp = sum(1 for r in _clean_residuals(100, seed=42) if iforest.predict(r))
    fpr = fp / 100
    assert fpr < 0.25, f"IForest FPR too high on clean: {fpr:.2f}"

    # very large residuals should trigger
    large = [20.0, 25.0, 30.0]
    hits = sum(1 for r in large if iforest.predict(r))
    assert hits > 0, "IForest didn't flag large residuals"
    print(f"OK (clean FPR={fpr:.2f}, large hits={hits}/3)")


def test_combined_detector_train_and_alert():
    print("test_combined_detector_train_and_alert ... ", end="", flush=True)
    clean = _clean_residuals(300)
    detector = AnomalyDetector(iforest_contamination=0.001)
    detector.train(clean)

    sim      = Simulator(motion="spin_z", rate_hz=100, realtime=False, seed=20)
    engine   = PhysicsEngine()
    injector = AttackInjector()
    onset    = 150

    fp_before = 0
    detected  = False
    for i, pkt in enumerate(sim.stream(max_packets=400)):
        if i == onset:
            injector.set_mode("drift")
            detector.set_attack_start(pkt.timestamp_ms)
        sp = injector.process(pkt)
        r  = engine.update(sp)
        if not r.initialized: continue
        alert = detector.update(r.residual_deg, sp.timestamp_ms)
        if alert.triggered:
            if i < onset: fp_before += 1
            else:         detected = True; break

    assert detected, "Combined detector failed to detect drift"
    assert fp_before < 3, f"Too many FP before attack: {fp_before}"  # IForest allows rare FP
    print("OK")


def test_detector_latency_is_reasonable():
    """Detection latency should be < 3000ms for drift attack."""
    print("test_detector_latency_is_reasonable ... ", end="", flush=True)
    clean = _clean_residuals(300)
    detector = AnomalyDetector()
    detector.train(clean)

    sim      = Simulator(motion="spin_z", rate_hz=100, realtime=False, seed=30)
    engine   = PhysicsEngine()
    injector = AttackInjector(drift_rate_deg_s=3.0)

    onset_ms = None
    latency  = None
    for i, pkt in enumerate(sim.stream(max_packets=600)):
        if i == 100:
            injector.set_mode("drift")
            onset_ms = pkt.timestamp_ms
            detector.set_attack_start(onset_ms)
        sp = injector.process(pkt)
        r  = engine.update(sp)
        if not r.initialized: continue
        alert = detector.update(r.residual_deg, sp.timestamp_ms)
        if alert.triggered and onset_ms is not None and alert.latency_ms is not None:
            latency = alert.latency_ms
            break

    assert latency is not None, "No detection within 600 packets"
    assert latency < 3000, f"Detection too slow: {latency}ms"
    print(f"OK (latency={latency}ms)")


if __name__ == "__main__":
    tests = [
        test_cusum_no_false_positives_on_clean,
        test_cusum_detects_freeze,
        test_cusum_detects_drift,
        test_cusum_detects_replay,
        test_iforest_trains_and_predicts,
        test_combined_detector_train_and_alert,
        test_detector_latency_is_reasonable,
    ]
    print(f"\nRunning {len(tests)} detector tests...\n")
    passed = failed = 0
    for t in tests:
        try:
            t()
            passed += 1
        except Exception as e:
            print(f"FAIL — {e}")
            import traceback; traceback.print_exc()
            failed += 1
    print(f"\n{'='*40}")
    print(f"Results: {passed} passed, {failed} failed")
