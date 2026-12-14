"""
Cross-runtime preprocessing parity tests for SFace, MobileFaceNet, teacher distillation,
benchmark harness, and Flutter OnDeviceVisionService tensor contracts.
"""

import re
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

cv2 = pytest.importorskip("cv2")
ort = pytest.importorskip("onnxruntime")

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
RESEARCH_DIR = REPO_ROOT / "research" / "k2_ufin"
sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(RESEARCH_DIR))

SFACE_ONNX = BACKEND_DIR / "models" / "face_recognition_sface_2021dec.onnx"
MFN_ONNX = BACKEND_DIR / "models" / "mobilefacenet_w600k.onnx"
FLUTTER_VISION_DART = REPO_ROOT / "apps" / "teacher_mobile" / "lib" / "core" / "ai" / "on_device_vision_service.dart"


def _synthetic_face_bgr(seed: int = 19) -> np.ndarray:
    rng = np.random.default_rng(seed)
    # Asymmetric color gradient + structured features so R vs B swap is strongly detectable.
    base = np.zeros((112, 112, 3), dtype=np.uint8)
    base[:, :, 0] = np.linspace(15, 90, 112, dtype=np.uint8)[None, :]       # Blue channel
    base[:, :, 1] = np.linspace(40, 200, 112, dtype=np.uint8)[:, None]      # Green channel
    base[:, :, 2] = np.linspace(220, 110, 112, dtype=np.uint8)[None, :]     # Red channel
    noise = rng.integers(0, 35, size=(112, 112, 3), dtype=np.uint8)
    bgr = np.clip(base.astype(np.int16) + noise, 0, 255).astype(np.uint8)
    cv2.circle(bgr, (38, 48), 10, (30, 50, 210), -1)
    cv2.circle(bgr, (74, 48), 10, (200, 70, 40), -1)
    cv2.ellipse(bgr, (56, 82), (18, 8), 0, 0, 180, (40, 40, 230), 2)
    return bgr


def _l2(vec: np.ndarray) -> np.ndarray:
    flat = vec.reshape(-1).astype(np.float32)
    return flat / max(1e-12, float(np.linalg.norm(flat)))


def test_sface_cv2_matches_onnx_runtime_rgb_255_and_rejects_bgr():
    if not SFACE_ONNX.is_file():
        pytest.skip("Pinned SFace ONNX model is not present in backend/models")

    bgr = _synthetic_face_bgr()
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)

    cv_sface = cv2.FaceRecognizerSF.create(str(SFACE_ONNX), "")
    cv_vec = _l2(cv_sface.feature(bgr))

    sess = ort.InferenceSession(str(SFACE_ONNX), providers=["CPUExecutionProvider"])
    in_name = sess.get_inputs()[0].name
    out_name = sess.get_outputs()[0].name

    rgb255_vec = _l2(sess.run([out_name], {in_name: rgb.astype(np.float32).transpose(2, 0, 1)[None]})[0])
    bgr255_vec = _l2(sess.run([out_name], {in_name: bgr.astype(np.float32).transpose(2, 0, 1)[None]})[0])
    norm_vec = _l2(sess.run([out_name], {in_name: ((rgb.astype(np.float32) / 127.5) - 1.0).transpose(2, 0, 1)[None]})[0])

    assert float(np.dot(cv_vec, rgb255_vec)) >= 0.99999
    assert float(np.max(np.abs(cv_vec - rgb255_vec))) < 1e-4
    # Confirm channel-swap or [-1, 1] normalization diverges substantially from cv2.FaceRecognizerSF.
    assert float(np.dot(cv_vec, bgr255_vec)) < 0.96
    assert float(np.dot(cv_vec, norm_vec)) < 0.5


def test_backend_sface_adapter_matches_k2_ufin_teacher_wrapper():
    torch = pytest.importorskip("torch")
    if not SFACE_ONNX.is_file():
        pytest.skip("Pinned SFace ONNX model is not present in backend/models")

    from app.worker.adapters.recognizer_adapter import RecognizerAdapter
    from train_stage_b_scratch import ONNXTeacherModel

    bgr = _synthetic_face_bgr(seed=77)
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    pil_rgb = Image.fromarray(rgb)

    recognizer = RecognizerAdapter(model_path=SFACE_ONNX)
    assert recognizer.namespace == "sface_128d_v1"
    backend_vec = np.asarray(recognizer.compute_embedding(pil_rgb).vector, dtype=np.float32)

    teacher = ONNXTeacherModel(model_path=str(SFACE_ONNX), device="cpu", input_range="rgb255")
    tensor = torch.from_numpy(((rgb.astype(np.float32) / 127.5) - 1.0).transpose(2, 0, 1)[None])
    teacher_vec = teacher(tensor).squeeze(0).cpu().numpy()

    assert float(np.dot(backend_vec, teacher_vec)) >= 0.99999
    assert float(np.max(np.abs(backend_vec - teacher_vec))) < 1e-4


def test_mobilefacenet_blob_matches_benchmark_rgb_normalized():
    if not MFN_ONNX.is_file():
        pytest.skip("Pinned MobileFaceNet ONNX model is not present in backend/models")

    bgr = _synthetic_face_bgr(seed=33)
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB).astype(np.float32)

    blob = cv2.dnn.blobFromImage(bgr, 1.0 / 127.5, (112, 112), (127.5, 127.5, 127.5), swapRB=True)
    bench_tensor = ((rgb / 127.5) - 1.0).transpose(2, 0, 1)[None]
    np.testing.assert_allclose(blob, bench_tensor, atol=1e-6)

    sess = ort.InferenceSession(str(MFN_ONNX), providers=["CPUExecutionProvider"])
    in_name = sess.get_inputs()[0].name
    out_name = sess.get_outputs()[0].name
    v_blob = _l2(sess.run([out_name], {in_name: blob})[0])
    v_bench = _l2(sess.run([out_name], {in_name: bench_tensor})[0])
    assert float(np.dot(v_blob, v_bench)) >= 0.999999


def test_flutter_build_onnx_input_floats_matches_sface_rgb255_contract():
    source = FLUTTER_VISION_DART.read_text(encoding="utf-8")
    match = re.search(
        r"static\s+Float32List\s+buildOnnxInputFloats\([^)]*\)\s*\{.*?\n\s*\}",
        source,
        re.DOTALL,
    )
    assert match is not None, "buildOnnxInputFloats not found in on_device_vision_service.dart"
    body = match.group(0)
    assert "modelId == 'option_3'" in body
    assert "inputFloats[idx] = p.r.toDouble();" in body
    assert "inputFloats[2 * planeSize + idx] = p.b.toDouble();" in body
    assert "inputFloats[idx] = p.b.toDouble();" not in body
