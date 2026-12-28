"""Cut roofcut_encoder.onnx in three so the server never holds its largest tensors and all weights at once.

The front (patch embedding, first stage, first downsample) is only convolutions and pointwise steps, so it
can run on overlapping strips and give the same numbers. The middle (second stage) has the widest tensors but
few weights; the back has the weights. Run from backend/ with `onnx` installed:
    python -m scripts.split_roofcut_encoder
"""
from pathlib import Path

import onnx
from onnx.utils import extract_model

MODELS = Path(__file__).resolve().parents[1] / "models"
PICTURE = "/Unsqueeze_4_output_0"
STAGE_1 = "/image_encoder/layers.0/downsample/conv3/c/Conv_output_0"
STAGE_2 = "/image_encoder/layers.1/downsample/conv3/c/Conv_output_0"
SHAPES = {PICTURE: [1, 3, "rows", 1024], STAGE_1: [1, 128, "out_rows", 128], STAGE_2: [1, 160, 64, 64]}
PARTS = (("front", PICTURE, STAGE_1), ("middle", STAGE_1, STAGE_2), ("back", STAGE_2, "image_embeddings"))


def main() -> None:
    whole = onnx.load(str(MODELS / "roofcut_encoder.onnx"))
    known = [v for v in whole.graph.value_info if v.name not in SHAPES]
    del whole.graph.value_info[:]
    whole.graph.value_info.extend(known + [
        onnx.helper.make_tensor_value_info(name, onnx.TensorProto.FLOAT, shape) for name, shape in SHAPES.items()])
    source = MODELS / "_whole.onnx"
    onnx.save(whole, str(source))
    try:
        for name, start, end in PARTS:
            extract_model(str(source), str(MODELS / f"roofcut_{name}.onnx"), [start], [end], infer_shapes=False)
    finally:
        source.unlink()


if __name__ == "__main__":
    main()
