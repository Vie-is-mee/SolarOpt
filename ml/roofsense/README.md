# RoofSense: mô hình đọc mái của SolarOpt

Một ảnh chụp thẳng từ trên xuống (0,3 m/điểm ảnh) vào, tám bản đồ ra: mái, tán cây, vật trên mái, ranh giữa các mặt
mái, độ dốc theo hai phương, chiều cao so với mặt đất, viền từng nhà. Máy chủ
([`roof_sense.py`](../../backend/app/services/roof_sense.py), [`roof_planes.py`](../../backend/app/services/roof_planes.py))
ghép chúng thành mặt mái phẳng, vật cản, cây và nhà bên để kỹ sư duyệt.

## Dữ liệu

| Bộ | Dạy điều gì | Giấy phép |
| --- | --- | --- |
| Ảnh không ảnh Hà Lan (PDOK, Beeldmateriaal Nederland), mùa hè và mùa xuân | ảnh đầu vào | CC BY 4.0 |
| 3DBAG LoD2.2 (3D geoinformation TU Delft, 3DGI) | mặt mái, độ dốc, hướng dốc | CC BY 4.0 |
| AHN, đo laser | chiều cao mái, cây, vật nhô trên mái | CC0 |
| SpaceNet 2: Thượng Hải, Khartoum, Paris, Las Vegas (WorldView-3) | biên mái vẽ tay trên ảnh vệ tinh: mái tôn, sân thượng, nhà sát nhau | CC BY-SA 4.0 |

Không dùng ảnh Google (điều khoản cấm), Ultralytics YOLO (AGPL) và RAMP (CC BY-NC, cấm thương mại).

**Nhãn được nắn theo ảnh cho từng nhà** (`lean` trong `build_dataset.py`). Ảnh không chụp thẳng đứng tuyệt đối nên mái cao
nằm lệch khỏi chân tường tới vài mét. Độ lệch bằng góc chụp nhân chiều cao, nên các nhà gần nhau cùng xác định góc chụp,
rồi mỗi nhà khớp biên của mình với chỗ đổi màu trên ảnh. Nhà không khớp thì bỏ khỏi huấn luyện.

## Chạy lại

```
python build_dataset.py /tmp/data --areas 72 --test 8
python train.py /tmp/data out --encoder mobilenet --epochs 400 --minutes 220 --workers 4
python kaggle_run.py kernel USER/solaropt-roofsense --encoders mobilenet && kaggle kernels push -p kernel
```

Chép `out/roofsense.onnx` vào `backend/models/`, hoặc trỏ biến `ROOFSENSE_MODEL` tới tệp. Không có tệp thì ứng dụng dùng
cách dò cũ (theo màu mái và nền nhà OpenStreetMap).

## Kết quả

Đo trên những thành phố không dùng để huấn luyện:

| | Bản đang dùng (mobilenet, 11,6 MB) | Bản lớn (98 MB) | Mức nền so sánh |
| --- | --- | --- | --- |
| Mái, IoU | 0,797 | 0,816 | 0,750 |
| Ranh giữa các mặt mái, IoU | 0,284 | 0,296 | |
| Vật trên mái, IoU | 0,073 | 0,097 | |
| Tán cây, IoU | 0,507 | | |
| Hướng dốc, sai số giữa | 4,6° | 3,5° | |
| Hướng dốc, trong khoảng 30° | 80% | 82,7% | 75,7% |
| Độ dốc, sai số trung bình | 13,7° | 12,9° | |
| Chiều cao, sai số trung bình | 2,74 m | 2,62 m | |

Vật nhỏ trên mái còn yếu, nên kết quả phần này luôn cần kỹ sư xem lại. Viền mái cuối cùng do
[`roof_outline.py`](../../backend/app/services/roof_outline.py) dò lại trên ảnh.

## Giới hạn

- Chưa có bộ mái Việt Nam kèm đo laser, nên sai số độ dốc và chiều cao ở Việt Nam chưa đo được. Các số trên là ở những
  thành phố không dùng để huấn luyện.
- Vật nhỏ hơn khoảng 1 m chỉ rộng ba điểm ảnh trên ảnh vệ tinh, thường bị bỏ sót. Cần chính xác hơn thì dùng ảnh drone.
- Chiều cao từ một ảnh là ước tính, dùng để có hình 3D ban đầu, không thay số đo.
