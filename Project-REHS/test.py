from ultralytics import YOLO

# 1. Load the ONNX model inside your workspace
model = YOLO("best.onnx")

# 2. Run the validation pass using your temporary mini-YAML configuration
metrics = model.val(data="check_val.yaml", rect=True)

# 3. Output the honest, post-patch mAP50 verification score
print("\n" + "="*40)
print(f"✅ Verified ONNX mAP50: {metrics.box.map50:.4f}")
print(f"📊 Verified ONNX mAP50-95: {metrics.box.map:.4f}")
print("="*40)
