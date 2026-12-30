# HANDOFF
Cập nhật 30/12/2026. Nhánh: feat/nhan-dien-mai. Pin lưu trữ, sơ đồ điện và nhân công không sửa.
Mục tiêu: đọc hình mái bất kỳ và vật trên mái; chưa có mô hình RoofDetail đã huấn luyện GPU trong sản phẩm.
QUAN TRỌNG: nhiệm vụ 05 chưa đạt cải thiện trên dữ liệu thật; không gọi toàn bộ vòng này thành công.

| Việc | Trạng thái và nơi tiếp tục |
|---|---|
| 04 Nhãn, hợp đồng, thước đo | Xong: ml/roofdetail/spec.py, labels.make, bench.py; planes_before.py giữ splitter HEAD ban đầu. |
| 05 Mặt mái, loại mái | Dở phần chất lượng thật: roof_planes.split_roof và roof_kind.roof_kind đã viết, synthetic đạt, dev thua bản cũ. |
| 06 Mạng gần, vật dán | Xong mã và CPU smoke: objects.py, train.py, kaggle_run.py, README.md; chưa huấn luyện GPU hay gửi Kaggle. |
| 07 Tích hợp | Xong và kiểm stand-in: roof_detail.py, roof_sense.py, roof_objects.py, geo.py, schemas.py và mã editor. |
| Queue xem mái tệ nhất | Đã xem 10 mái tệ nhất của mỗi sweep mới (20 bản ghi); chỉ sửa nguyên nhân chung, không mã hóa ID. |

## Quyết định và sửa lỗi
- Kênh/gsd/size tập trung tại spec.py: RGB384, 0,15m, 12 maps. Dockerfile.backend chép hợp đồng dùng chung.
- Nhãn dùng lean/outline_flags/paint; dịch AHN cùng từng nhà, không lấy laser ở tọa độ ảnh đã lệch.
- Vùng không khớp, thiếu laser, vật nhỏ hơn độ phân giải, blob phẳng nhìn thấy và loại vật thật chưa biết được đánh unknown.
- Một frame cho mỗi vùng; crop chỉ cấp phát phần cần; lấy mẫu laser gốc, giải phóng raster trước vùng kế tiếp.
- Splitter cũ/seat_planes giữ tương thích; splitter mới dùng vector bất kỳ, strips, độ cao và các gợi ý mạng.
- Redteam bắt và đã sửa: quận cùng thành phố lọt train/dev; bậc .45/.60m bị nhập vì ngưỡng .65m.
- Ngưỡng bậc nay >.4m; kiểm .39/.40/.45/.60m và mái A liên tục không bị chẻ giả.
- Xem mái tệ phát hiện đạo hàm tường tạo dốc giả; lọc lân cận diềm chỉ khi còn đủ mẫu và phần trong >=65% phẳng.
- Tích hợp: tile/crop 0,15m, half-turn đổi dấu vector, cùng khóa và giải phóng mạng, fallback khi thiếu/hỏng model.
- Vật tách bằng rim, loại hợp lệ, chiều cao ghi giả định, tối đa30 theo confidence; vẫn là đề xuất kỹ sư xác nhận.
- API thêm roof_kind/kind, RoofFace cho200 đỉnh; trình duyệt giữ hướng bất kỳ/cao độ/đỉnh chung, hiện loại trong panel cũ.
- Kaggle generator tạo notebook thật nhiều cell, private GPU; kiểm cấu trúc nbformat và AST; không đọc tài khoản hay gửi phiên.

## BEFORE / AFTER cuối cùng
Cùng thước đo, seed và mẫu34 nhà trên4 vùng Hà Lan; KHÔNG phải độ chính xác ở Việt Nam.
Laser = slope nhãn; RoofSense = slope mạng đang dùng; objects luôn mạng cũ. Chỉ dùng JSON cuối, không dùng sweep lỗi trước đó.
| Vùng | Laser F1 cũ→mới | Laser diện tích đúng% | RoofSense F1 cũ→mới | RoofSense diện tích đúng% |
|---|---:|---:|---:|---:|
| delft-0 | .638298→.476190 | 78.895→61.310 | .604651→.521739 | 73.517→84.166 |
| delft-1 | .225806→.065217 | 54.337→5.333 | .292683→.113208 | 63.154→51.149 |
| eindhoven-0 | .416667→.164384 | 26.027→17.352 | .526316→.533333 | 62.582→62.346 |
| eindhoven-1 | .490566→.394737 | 59.013→55.938 | .541667→.360656 | 63.372→54.010 |
| Tổng | .428571→.256579 | 57.915→35.189 | .494118→.370732 | 66.759→65.645 |
Vật thật, mạng cũ: F1=0.11904761904761904, recall=0.06666666666666667; không phải điểm vật dán hay mái Việt Nam.
- Cả4 sweep cuối exit0; var/bench_final_status.json, bench_{old,new}_{laser,roofsense}_roofsense.json và bench_final_*.log.
- Thời gian cũ/mới: laser48.59/79.92s, RoofSense43.97/53.59s; laser mới vượt mục tiêu khoảng1 phút mặc định.

## Kiểm tra thật
- Lead chạy toàn bộ frontend:278 dấu pass, exit0; tsc exit0; build exit0,149 modules (cảnh báo bundle>500kB).
- Bộ backend liên quan đủ7 tệp:97 passed in57.54s, exit0; lần trước97 passed in59.07s.
- Nhãn/bench riêng11 passed7.56s; vật/train/notebook36 passed15.17s.
- Geometry+redteam+legacy37 passed36.83s; gồm60 exact +60 noisy, thời gian/tiling/200đỉnh/hole.
- Tích hợp+legacy+city redteam28 passed8.75s; read-place/detect14 pass.
- CPU smoke exit0 trong66.33s: loss giảm; ONNX11,406,596 bytes, opset13, [1,12,384,384], OpenCV/PyTorch maxdiff7.45e-8.
- var/smoke có last.pt/log.json/ONNX/contact sheet; chỉ là smoke random weights, không đưa vào backend/models.
- git diff --check sạch trước bàn giao; chưa chạy toàn bộ backend suite (reviewer chạy).
- Chưa chạy --all, GPU train, mô hình mới trên thành phố ngoài lab, benchmark mái Việt Nam hay phát hành.

## Vấn đề còn lại
- Mới thua cũ ở mọi vùng với laser; với RoofSense chỉ eindhoven-0 tăng F1. Không đạt yêu cầu cải thiện thực địa.
- Hip/multi còn collapse về1 mặt hoặc vỡ thành nhiều mặt; nhãn độ cao/bậc từ AHN còn bất định.
- Truth vẫn chứa mảnh nguồn<4m², trong khi prediction bắt buộc>=4m²; giữ nguyên thước đo, không sửa số chuẩn để đẹp điểm.
- Tích hợp mới chưa có model huấn luyện thật, chỉ kiểm stand-in/thiếu/hỏng model và mạng cũ.

## Next step
1. Reviewer chạy full backend suite; ưu tiên sửa split_roof trên các nhóm hip/multi và kiểm độc lập nhãn step/height trước khi công bố cải thiện.
2. Giữ nguyên seed/mẫu/scorer/planes_before; đọc các house records tệ nhất và sửa nguyên nhân chung, chạy lại4 sweep cùng bộ97 tests.
3. Khi dev đạt và các kiểm tra sạch, reviewer huấn luyện GPU bằng notebook, mang roofdetail.onnx về, đo thành phố chưa thấy và kiểm memory512MB.
4. Không gắn điểm Hà Lan/vật dán cho mái Việt Nam; kỹ sư vẫn xác nhận mọi đề xuất. Không push/merge/publish trong phiên này.
