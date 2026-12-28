# Mô hình chạy trên máy chủ

| Tệp | Dùng để | Nguồn, giấy phép |
|---|---|---|
| roofsense.onnx | đọc mặt mái, vật cản, cây, chiều cao | huấn luyện cho SolarOpt, xem `ml/roofsense/README.md` (dữ liệu CC BY 4.0, CC0, CC BY-SA 4.0) |
| roofcut_front.onnx, roofcut_middle.onnx, roofcut_back.onnx, roofcut_decoder.onnx | dò viền mái theo điểm bấm hoặc khung | chuyển sang ONNX từ MobileSAM, Apache-2.0, https://github.com/ChaoningZhang/MobileSAM; `roofcut_encoder.onnx` được cắt bằng `backend/scripts/split_roofcut_encoder.py` (bản gốc lấy từ lịch sử git) |

Thiếu tệp nào thì phần đó tự tắt, ứng dụng vẫn chạy.
