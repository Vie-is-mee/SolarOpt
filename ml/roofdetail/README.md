# RoofDetail: đọc mặt mái và vật nhỏ

RGB 0..255, NCHW 384 × 384 ở 0,15 m/điểm ảnh; chuẩn hóa nằm trong mạng. Thứ tự 12 bản đồ và bit nhãn chỉ định tại spec.py. Đây là U-Net MobileNetV3-Large, ONNX opset 13, cố định 384, kiểm tra bằng OpenCV DNN với sai lệch tối đa 1e-3 và kích thước tối đa 14 MB.

Nhãn Hà Lan không phải số đo độ chính xác trên mái Việt Nam. Vật dán là dữ liệu tổng hợp, không được gọi điểm này là độ chính xác trên vật thật. Mặt mái, độ dốc, vật cản vẫn cần kỹ sư xác nhận. Ảnh Việt Nam không nhãn không được đưa vào huấn luyện hoặc tính điểm.

## Chạy tại máy

    $env:PYTHONUTF8='1'
    python ml/roofdetail/train.py lab/train var/smoke --smoke
    python ml/roofdetail/train.py lab/train var/roofdetail --minutes 240

Đọc một vùng và một chuyến bay mỗi lần, cắt ảnh rồi giải phóng vùng. --smoke dùng CPU, đóng băng encoder, trọng số ngẫu nhiên và lặp một ảnh để xác nhận loss giảm; không tải trọng số. Chạy thường ưu tiên trọng số torchvision đã có trong cache; --download-weights mới cho tải. Cả hai lưu last.pt, log.json, roofdetail.onnx, validation.jpg (24 ảnh). Chạy lại cùng thư mục đầu ra để tiếp tục optimizer và số bước. Danh sách thành phố huấn luyện trùng dev/test sẽ báo lỗi. Giới hạn phút được kiểm từng bước và giảm learning rate về 1% trước khi lưu.

Bit known quyết định từng điểm ảnh có được chấm loss. Vật thật không có loại; các loại chỉ được học tại vật có nhãn đã biết. Fold, step, rim được dung sai dịch một điểm ảnh. Phép xoay và lật tác động cả vector dốc; scale 0,8–1,3; ảnh được giảm xuống 0,2–0,45 m/điểm ảnh rồi phóng lại, đổi màu, mờ khí quyển, cháy sáng và JPEG, giữ một phần ảnh sắc nét. Vật được dán vào khoảng 70% ảnh huấn luyện. Bảng real_labels và pasted_objects riêng biệt, seed đánh giá khác seed huấn luyện.

objects.py vẽ ở 4 lần độ phân giải rồi giảm; kích thước tính bằng mét, cùng một hướng nắng trên ảnh, bóng cắt tại biên mái. Bình thép đứng/nằm, bình nhựa, máy nước nóng, điều hòa, thông gió/ống khói, giếng trời/tấm sáng, pin mặt trời và tum có nhãn vật/viền/loại. Vết nước, vết bẩn, miếng vá và miếng lấy từ chính mái là đối chứng âm qua cùng phép xử lý mép. Không dán đè vật laser hoặc qua đường gấp.

## Kaggle

    python ml/roofdetail/kaggle_run.py var/kaggle-roofdetail ACCOUNT/solaropt-roofdetail --areas 80 --minutes 270

Cần đặt KAGGLE_CONFIG_DIR tới thư mục tài khoản được phép của dự án; bộ tạo không đọc hoặc in nội dung. Lệnh chỉ tạo notebook thật nhiều cell, kiểm nbformat và cú pháp từng cell; không gửi phiên. kernel-metadata.json đặt private, internet, GPU, kernel_type=notebook và code_file=run.ipynb. Notebook tải ba vùng đồng thời, hai ảnh mỗi vùng; loại thành phố dev/test khỏi 80 vùng huấn luyện, tạo nhãn, huấn luyện và kiểm đủ bốn kết quả. Thiếu bước bắt buộc báo lỗi, dù Kaggle có ghi COMPLETE. Không có gói mới được cài tự động. Các mô-đun dùng giấy phép BSD/MIT/Apache; nguồn ảnh và nhãn giữ giấy phép gốc như mô tả RoofSense.
