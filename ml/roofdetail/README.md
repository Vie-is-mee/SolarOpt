# RoofDetail đọc mặt mái và vật nhỏ

U-Net dùng MobileNetV3-Large, nhận RGB 0–255 dạng NCHW 384 × 384 với độ phân giải 0,15 m/điểm ảnh. Mạng tự chuẩn hóa đầu vào. Xem `spec.py` để biết thứ tự 12 bản đồ và các bit nhãn. Mô hình ONNX cố định kích thước, opset 13, tối đa 14 MB. Khi xuất, chương trình chạy cùng ảnh qua PyTorch và OpenCV DNN, dừng nếu sai lệch tuyệt đối lớn nhất vượt 0,001.

Nhãn Hà Lan không đại diện cho độ chính xác trên mái Việt Nam. Kết quả trên vật dán chỉ phản ánh thử nghiệm tổng hợp. Ảnh Việt Nam không nhãn không tham gia huấn luyện hoặc tính điểm. Kỹ sư vẫn cần xác nhận mặt mái, độ dốc và vật cản.

## Chạy tại máy

    $env:PYTHONUTF8='1'
    python ml/roofdetail/objects.py lab/train var/look/paste.jpg
    python ml/roofdetail/train.py lab/train var/smoke10 --smoke

Lệnh đầu tạo ảnh ghép 48 ô trên mái Hà Lan, thu nhỏ về độ nét 0,2–0,3 m/điểm ảnh rồi phóng lại. Dùng thư mục đầu ra mới cho lần thử đầu tiên. Chế độ `--smoke` dùng CPU, trọng số ngẫu nhiên, cố định encoder và lặp lô hai ảnh để kiểm tra loss giảm. Phép thử gồm cả đánh giá, xuất ONNX và so sánh với OpenCV. Không tải trọng số. Chạy thật cần máy đủ RAM và GPU, ví dụ

    python ml/roofdetail/train.py lab/train var/roofdetail --minutes 240 --workers 4 --batch 16

Chương trình dùng trọng số torchvision trong bộ nhớ đệm nếu có. Chỉ `--download-weights` mới cho phép tải. Dữ liệu train phải tách thành phố khỏi cả dev và test. Chỉ dev tham gia chọn mô hình. Mỗi vùng có thể chứa nhãn đã tạo sẵn trong `.labels_Actueel_orthoHR` và `.labels_2023_orthoHR`. Nếu thiếu, chương trình tạo nhãn lần lượt từng ảnh trong thư mục tạm bên trong thư mục đầu ra. Mỗi tiến trình đọc năm mảng `.npy` qua ánh xạ bộ nhớ, không lưu sẵn các ảnh cắt dùng để học.

## Huấn luyện và chọn mô hình

Mỗi mẫu lấy một vùng cắt mới có xoay, lật, đổi tỉ lệ 0,8–1,3 và xoay hoặc lật cả vectơ dốc. Khoảng 70% ảnh được dán vật. Một số ảnh giữ độ nét gốc, số còn lại mô phỏng độ phân giải 0,2–0,45 m/điểm ảnh. Chương trình còn thay đổi màu, tương phản, sương mờ, cháy sáng và nén JPEG. Vật được vẽ ở độ phân giải gấp bốn lần theo kích thước mét, khớp độ sáng với mái, tránh vật laser và đường gấp. Hướng bóng dựa vào phía tối ngoài mép mái hoặc chọn ngẫu nhiên khi không đủ dấu hiệu. Vết bẩn, nước đọng, miếng vá và mảnh lấy từ chính mái là mẫu âm.

Mặc định mỗi bước dùng 16 ảnh, học cả thống kê BatchNorm. GPU dùng độ chính xác hỗn hợp. Tốc độ học tăng trong 6% thời gian đầu, sau đó giảm theo cosin về 1%. Nếu chạm giới hạn số bước trước, lịch học bám theo số bước. Nhật ký in số giây mỗi bước và phần trăm thời gian chờ dữ liệu từ bước đầu, sau đó khoảng 30 giây một lần. Không tái dùng lô ảnh ở chế độ thường.

Chỉ các bit `known` mới góp vào loss. Chỉ học loại vật ở vật có nhãn loại. BCE tăng trọng số mẫu dương theo kênh và cộng Dice trên cả lô, thêm hằng số vào mẫu số để ổn định khi nhãn thưa. Độ dốc dùng Smooth L1. Với fold, step và rim, cả loss và IoU cho phép lệch một điểm ảnh mỗi phía (±0,15 m, tổng khoảng dung sai 0,30 m). Số điểm khớp lấy giá trị nhỏ hơn giữa hai chiều so sánh để tránh thưởng cho vệt quá dày.

Cứ bốn epoch và khi kết thúc, chương trình đánh giá trung bình trượt của trọng số (EMA) trên 384 vị trí cố định của dev. Hai bảng `real_labels` và `pasted_objects` dùng cùng vị trí. Bảng vật dán dùng hạt giống riêng với tập học, thay đổi ngoại hình và loại vật thật khỏi phép chấm vật. Bảng ghi IoU từng kênh phân loại, sai số tuyệt đối trung bình góc dốc và sai số hướng trên mái dốc hơn 10°. Kênh thiếu dữ liệu ghi `null`. Vật được ghép một đối một từ IoU 0,5, tách vật chạm nhau bằng viền. Số tìm thấy và số báo sai tính trên 100 m² mái được chấm, chia theo diện tích dưới 1 m², từ 1 đến dưới 4 m² và từ 4 m² trở lên.

Điểm chọn EMA bằng tổng IoU thật của roof, fold, step, object, rim, cộng IoU tổng hợp của object và rim, cộng trung bình IoU năm loại vật dán, trừ sai số dốc chia 90 và sai số hướng chia 180. Kênh chưa có IoU đóng góp 0, sai số thiếu bị trừ 1. `best.pt`, `roofdetail.onnx` và ảnh ghép 24 ô `validation.jpg` ứng với EMA tốt nhất. `last.pt` lưu mô hình hiện tại cùng EMA, optimizer, bộ điều chỉnh độ chính xác và lịch sử. `log.json` ghi danh sách ảnh, hạt giống, kết quả từng lần đánh giá và phép kiểm ONNX. Hai tệp cuối được cập nhật sau mỗi lần đánh giá và khoảng 10 phút một lần khi học. Chạy lại cùng thư mục, cùng ảnh và hạt giống để tiếp tục từ checkpoint của phiên bản này.

## Tạo notebook Kaggle

    python ml/roofdetail/kaggle_run.py var/kaggle-roofdetail ACCOUNT/solaropt-roofdetail --areas 80 --minutes 270

Đặt `KAGGLE_CONFIG_DIR` tới thư mục tài khoản được phép trong dự án. Bộ tạo chỉ kiểm tra sự hiện diện của biến, tạo notebook nhiều cell và kiểm tra nbformat cùng cú pháp từng cell. Lệnh không gửi phiên. Metadata đặt chế độ riêng tư, bật GPU và internet, `kernel_type=notebook`, `code_file=run.ipynb`. Không tự cài thêm gói.

Notebook tải tối đa ba vùng cùng lúc, giới hạn 180 giây mỗi vùng. Bốn tiến trình tạo nhãn, giới hạn 240 giây mỗi vùng cho cả hai chuyến bay. Mỗi giai đoạn cần ít nhất 60 trong 80 vùng train và có cả Delft lẫn Eindhoven trong dev. `download.json` và `labels.json` ghi rõ các vùng thiếu. Tổng ngân sách 8 giờ tính từ đầu notebook. Thời lượng học tự giảm để dành ít nhất 12 phút cho khởi động, đánh giá cuối, xuất và kiểm tra. Cell cuối kiểm đủ bảy tệp, số vùng, hai bảng và sai lệch ONNX. Cần xem cả báo cáo từng bước dù Kaggle ghi COMPLETE.
