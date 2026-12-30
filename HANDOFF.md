# Bàn giao SolarOpt ngày 30/12/2026
Nhánh feat/nhan-dien-mai. Mục tiêu là đọc hình dạng mặt mái và vật cản từ ảnh trên cao.
Mọi số liệu ảnh dưới đây chỉ dùng dữ liệu Hà Lan, chưa đo độ chính xác trên mái Việt Nam. Điểm vật dán chỉ có ý nghĩa trên ảnh tổng hợp.

## Trạng thái
- 00 đã đọc. Xem viec/00_mai_chung.md và ml/roofdetail/spec.py để biết 12 kênh và quy ước tọa độ.
- 08 đã làm (viec/08_nhan_dung_cho.md). labels.make khớp cao độ bền vững trên bản đồ, nội suy laser có lỗ, ước lượng độ nghiêng theo ảnh và vùng, chiếu từng mặt và đỉnh vật theo cao độ, ưu tiên phần cao che phần thấp.
- So cao độ tại cạnh chung thật để tránh bậc giả trên mái dốc. Bỏ chấm vật trong dải sát bậc do laser trộn hai cao độ. bench.compare loại mặt dưới 4 m² ở cả hai phía, lấy mẫu theo tần suất nhóm.
- 09 đã làm, đạt ngưỡng với dốc chính xác và laser có cao độ (viec/09_mat_mai_chiu_nhieu.md). roof_planes.split_roof chọn đường cắt và ghép ô theo độ nhiễu, giảm trọng số gần mép, khớp lại biên.
- RoofSense chưa đạt mức tăng 0,08. roof_sense._sense_planes dùng lại split_planes cũ để chia hình, đo lại vectơ trong mỗi mặt để giữ góc bất kỳ. RoofDetail vẫn dùng split_roof. planes_before.py giữ nguyên.
- 10 đã làm, chưa chạy GPU (viec/10_huan_luyen_that.md). train.py đọc mmap, cắt mới, lô 16, AMP, EMA, chọn bản tốt nhất trên hai bảng 384 vị trí cố định. Dung sai 1 pixel mỗi phía là ±0,15 m.
- kaggle_run.py tạo notebook riêng tư, giới hạn 8 giờ, cần đủ 60/80 khu train và cả hai thành phố dev, tạo nhãn bằng 4 tiến trình. Xem ml/roofdetail/README.md. Đã xem 48 ô var/look/paste.jpg và chỉnh bóng, màu, viền.
- 07 đã nối sản phẩm, kiểm với mô hình thay thế. Chưa có trọng số RoofDetail huấn luyện thật.

## BEFORE / AFTER trên bốn khu dev Hà Lan
Ảnh Actueel, seed 41029, 16 nhà mỗi khu, 64 nhà, 300 mặt chuẩn. F1 ghép một-một tại IoU ≥ 0,5. Cùng nhà và đầu vào cho hai bộ chia. Dòng tổng cộng dồn số mặt.
| Khu | Gấp mái m trước→sau | Tường m trước→sau | Mái chấm vật % trước→sau | Dốc đúng cũ→mới | Laser cũ→mới có cao độ | Mới bỏ cao độ | RoofSense cũ→mới |
|---|---|---|---|---|---|---|---|
| delft-0 | 0,90→0,15 | 0,30→0,30 | 44,64→51,96 | 0,5128→0,9011 | 0,5400→0,6024 | 0,5843 | 0,5977→0,6222 |
| delft-1 | 0,75→0,15 | 0,30→0,30 | 14,92→49,06 | 0,4605→0,8085 | 0,3116→0,3694 | 0,4238 | 0,3086→0,4337 |
| eindhoven-0 | 0,15→0,00 | 0,15→0,15 | 35,96→49,11 | 0,8810→0,9663 | 0,6598→0,8095 | 0,5227 | 0,8293→0,7901 |
| eindhoven-1 | 0,60→0,15 | 0,45→0,60 | 36,33→56,25 | 0,6087→0,8770 | 0,3721→0,4663 | 0,4049 | 0,4459→0,4720 |
| Tổng F1 | | | | 0,5937→0,8721 | 0,4296→0,5175 | 0,4644 | 0,4918→0,5382 |
- Hai nhóm ≥20 mặt đều tăng. Theo thứ tự dốc đúng, laser có cao độ, RoofSense, hip_or_more (38) đạt 0,7042→0,9351 / 0,3896→0,5625 / 0,3768→0,4545. several_levels (244) đạt 0,5326→0,8507 / 0,4091→0,4727 / 0,4777→0,5255.
- Chỉ có 6 mặt bằng, 12 mặt chữ A, không có mẫu một dốc. Laser bỏ cao độ chỉ tăng 0,0348. Số liệu không phải phép đo trên thành phố giữ kín.
- Khoảng cách là trung vị theo pixel đường có nhãn biết được, tìm cạnh ảnh cùng hướng trong 3 m. Tập nhà đủ tin cậy trước và sau khác nhau. Tường eindhoven-1 xấu hơn 0,15 m.
- Delft-0 còn 267/352 nhà nhiều cao độ khi đòi chênh trung vị >0,4 m trên ≥2 m giữa cùng cặp mặt lớn, có tính phần xây nối. Đếm pixel rời trước đó cho 293/352. Đã lấy mẫu và chạy lại sau khi sửa.
- Lệnh tại gốc với PYTHONUTF8=1, OPENBLAS_NUM_THREADS=1, OMP_NUM_THREADS=1, chạy riêng từng việc để đủ RAM.
  python ml/roofdetail/bench.py --compare --slopes exact,laser,roofsense --before var/labels_before.py --out var
- Mất 194,2 giây khi có mạng RoofSense cục bộ. Xem var/bench_compare.json và var/lead10-finalbench.log. Nếu cần dựng lại bản cũ, lấy ml/roofdetail/labels.py tại 0989678. var/ không lưu trong Git.

## Kiểm tra độc lập và hàng đợi roof_kind đã làm
- var/audit08/ lưu 4 ảnh ghép, seed 20261230, 10 nhà ngẫu nhiên mỗi khu có ≥28 pixel nếp. Xem bằng mắt thấy 33/40 nếp chính khớp, 7 chưa rõ. Delft-0 #1,6,8, Delft-1 #6, Eindhoven-1 #2,6,10. Delft-1 #10 có vật trùng tán cây. Kiểm tra định tính, không phải điểm đúng sai.
- 14 biên khó × 5 kiểu đo đều kín, hợp lệ. Đã sửa và chạy lại hai lỗi. Mái chữ A thiếu laser một phía trả hai cao độ 1,5 m. Bậc chéo tường trên hình xoay 19° cho hai mặt lệch 1,5 m. Xem var/lead10-attack.log.
- roof_kind phân biệt sống với khe, nhận mái chữ A có phần nối nhỏ, hạ độ chắc chắn khi mặt phụ gần nằm ngang, đòi chuỗi mặt dốc kề nhau cho vòm và răng cưa. Không dùng mã nhà trong quy tắc.
- Mười tên cần xem lại trên mặt tách từ dốc đúng, ghi 8 số cuối identificatie. Tất cả có sure=false. Xem var/lead10-kinds-final.log, ba cột tên theo dốc đúng, laser và RoofSense cũ.
| Khu | Mã nhà và tên còn nghi | Lý do |
|---|---|---|
| delft-0 | 00022892 chữ L/T, 00022960 mái gãy | Có mặt bằng và dải rất thoải xen mặt dốc |
| delft-1 | 00001999 tự do, 00026362 chữ L/T | Các dãy bị ngắt bởi mặt bằng hoặc gần bằng |
| eindhoven-0 | 00306997 chữ A, 00307397 chữ A, 00307001 mái gãy | Phần nối bên hông hoặc đoạn dốc ngắn |
| eindhoven-1 | 00295252 chữ L/T, 00295337 chữ A, 00295529 chữ L/T | Mặt phụ thoải hoặc nhiều sàn bằng, tên đổi theo nguồn |

## Kiểm thử thực tế
- python check.py py với test_roofdetail_labels, test_roof_planes_shapes, test_roof_sense, test_roof_detail và hai tệp redteam đạt 75 passed in 37.78s. test_roofdetail_objects riêng 41 passed in 10.78s. Chạy chung từng hết RAM. Sau chỉnh tên lần cuối, chạy lại shapes, sense và detail đạt 52 passed in 27.50s.
- python ml/roofdetail/train.py lab/train var/smoke10b --smoke đạt 8 bước CPU, lô 2, 34,55 giây, loss 2,35181→2,14359. ONNX 11.446.697 byte, 1×12×384×384, sai số tối đa OpenCV 1,12e-7. Đây chỉ là kiểm tra đường chạy.
- Tạo nhãn Actueel từng khu mất 2,92–11,78 giây, đỉnh bộ nhớ tiến trình 305,83–315,14 MB. Ca chia 8.000 điểm có cao độ tăng 26,9 MB. Chưa đo mọi trường hợp.
- python check.py tsc và build thoát 0. Chạy toàn bộ node hai lần chỉ trượt quickShadows (2,99 và 2,04 ms so với 2 ms). 34 tệp còn lại chạy chung và scripts/sun-timeline.test.mjs chạy riêng đều thoát 0.
- Chưa chạy toàn bộ backend, tải dữ liệu, Kaggle, GPU hay đánh giá thành phố giữ kín. Chưa đẩy nhánh.

## Next step
Người duyệt xem lại bảy mái chưa rõ, tán cây và tường Eindhoven-1, chạy toàn bộ backend rồi mới chạy notebook GPU riêng tư trên tài khoản được phép. Kiểm từng báo cáo và đủ bảy đầu ra, đo thành phố giữ kín trước khi đưa trọng số vào sản phẩm. Giữ cách chia RoofSense cũ cho đến khi vượt cả hai điều kiện của 09.
