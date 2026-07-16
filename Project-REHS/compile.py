import os
import numpy as np
from PIL import Image
from hailo_sdk_client import ClientRunner

# --- 1. CONFIGURATION ---
model_name = "custom_yolo"
onnx_path = "best.onnx"
calib_dir = "./images"  
output_hef_path = "best.hef"

# --- 2. PREPARE CALIBRATION DATA ---
def get_calib_dataset():
    valid_extensions = ('.jpg', '.jpeg', '.png', '.bmp')
    image_files = [os.path.join(calib_dir, f) for f in os.listdir(calib_dir) 
                   if f.lower().endswith(valid_extensions)]
    
    print(f"Found {len(image_files)} calibration images.")
    
    images_list = []
    for img_path in image_files:
        try:
            with Image.open(img_path) as img:
                if img.mode != 'RGB':
                    img = img.convert('RGB')
                
                # Resize to your custom network size (width=608, height=416)
                img = img.resize((608, 416))
                img_array = np.array(img, dtype=np.float32) / 255.0
                images_list.append(img_array)
        except Exception as e:
            print(f"Skipping broken image {img_path}: {e}")
            
    dataset_array = np.array(images_list, dtype=np.float32)
    return {'custom_yolo/input_layer1': dataset_array}

# --- 3. COMPILATION PIPELINE ---
print("Initializing Hailo Client Runner...")
runner = ClientRunner()

print("Parsing ONNX model (Cutting off unsupported NMS heads)...")
# FIXED: Stripped hw_arch completely so the parser doesn't choke
hn, npz = runner.translate_onnx_model(
    onnx_path, 
    model_name, 
    end_node_names=["/model.23/Transpose"]
)

print("Optimizing and Quantizing weights to INT8...")
runner.optimize(get_calib_dataset())

print("Compiling network into target HEF binary...")
# FIXED: Keeps the plain compile call that matches the API signature
hef = runner.compile()

print(f"Saving finalized binary to {output_hef_path}...")
with open(output_hef_path, "wb") as f:
    f.write(hef)

print("Success! Your best.hef file is ready for deployment.")
