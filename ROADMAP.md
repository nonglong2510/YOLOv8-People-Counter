# Lộ trình phát triển — hệ thống đếm người cho nhà hàng

## Mục tiêu

Chuyển ứng dụng YOLOv8 hiện tại thành dashboard web theo dõi số người và sức chứa nhà hàng, sau đó bổ sung đếm lượt vào/ra ẩn danh và tích hợp chương trình khách hàng thân thiết. Tách rõ ba khái niệm:

- **Số người hiện diện:** số người nhìn thấy trong một khung hình; bản hiện tại có thể đếm cả nhân viên.
- **Lượt khách:** số lượt vào/ra qua cửa trong một khoảng thời gian; cần tracking và vùng/vạch đếm, không thể suy ra bằng cách cộng số đếm của các frame.
- **Khách quen:** khách có mã thành viên/định danh tự nguyện được nối giữa các lần ghé; tracking ID tạm thời không cung cấp khả năng này.

## Nền tảng hiện có

- Python 3.10/3.11, OpenCV, Ultralytics YOLOv8, SQLite.
- Nhận diện `person`, hiển thị bounding box và số người.
- Làm mượt số đếm, trạng thái sức chứa và cảnh báo.
- Ghi phiên thủ công hoặc theo lịch tuần, xem lịch sử, xuất CSV.
- Giao diện OpenCV tiếp tục được giữ làm lựa chọn ổn định trong khi chuyển dần sang web.

## Giai đoạn 1 — Dashboard web trực tiếp (đã triển khai)

- FastAPI phục vụ giao diện web trên `127.0.0.1`; camera được mở một lần trong tiến trình Python.
- Cung cấp luồng hình MJPEG, số người, FPS, trạng thái sức chứa và nút tạm dừng/tiếp tục.
- Giữ OpenCV làm giao diện mặc định; chọn web bằng `python main.py --interface web`.
- Bản web chưa có quản lý phiên, lịch, lịch sử, CSV hoặc nhận diện/ID khách.

**Điều kiện hoàn thành:** endpoint và worker camera được kiểm thử bằng camera giả; kiểm tra thực tế luồng camera trên máy trước khi demo.

## Giai đoạn 2 — Chuyển chức năng quản lý sang web (đã triển khai)

1. Thêm API và giao diện bắt đầu/kết thúc phiên thủ công.
2. Thêm tạo, chỉnh sửa, bật/tắt và xóa lịch tuần; dùng chung quy tắc kiểm tra lịch hiện có.
3. Ghi mẫu số người vào SQLite trong worker webcam; tự đóng phiên khi lịch kết thúc hoặc ứng dụng dừng, đồng thời cho phép kết thúc sớm một ca theo lịch.
4. Thêm lịch sử tối đa 20 phiên gần nhất và endpoint tải CSV toàn bộ phiên.
5. Dùng chung một luồng webcam trong ứng dụng web; không chạy đồng thời hai giao diện với cùng camera.

**Kiểm thử:** API phiên/lịch/CSV và monitor được kiểm thử bằng SQLite tạm, webcam giả; dữ liệu tiếp tục dùng schema SQLite đang có.

## Giai đoạn 3 — Đếm lượt qua cửa ẩn danh (nguyên mẫu đã triển khai)

1. **Đã triển khai trên web:** tracking ID tạm thời cho từng người, hiển thị ID trên luồng camera và danh sách ID đang thấy.
2. **Đã triển khai trên web:** vẽ hai đầu vạch và chọn một điểm phía trong để xác định hướng vào/ra; cấu hình được lưu trong SQLite.
3. **Đã triển khai:** chỉ ghi crossing khi có phiên đang chạy; lưu lượt vào/ra vào phiên, lịch sử và CSV. Vạch bị khóa trong phiên để giữ cách tính nhất quán.
4. **Giảm nhiễu cơ bản:** dùng điểm chân, vùng chết hai bên vạch và xác nhận vị trí qua hai khung hình liên tiếp; trạng thái track hết hạn sau khi mất dấu.
5. Cần đo sai số thực tế ở góc cửa nhà hàng; người quay đầu, che khuất và nhiều người đi sát nhau vẫn có thể gây đếm thiếu/thừa.
6. Đánh giá riêng sai số đếm hiện diện, lượt vào/ra và ID bị đổi/lặp; không coi lượt qua vạch là khách duy nhất.

ID chỉ có hiệu lực trong phiên; không dùng để nhận ra một người ở lần ghé sau.

## Giai đoạn 4 — Khuyến mãi khách mới và khách quay lại

Ưu tiên QR/thẻ/mã thành viên tự nguyện hoặc tích hợp POS:

1. Khách chủ động quét mã hoặc cung cấp mã thành viên.
2. Liên kết lượt ghé với hồ sơ thành viên theo chính sách rõ ràng; khách không tham gia vẫn được phục vụ bình thường.
3. Áp dụng luật khuyến mãi minh bạch dựa trên số lần ghé hoặc giao dịch, không dựa trên cảm xúc hay thuộc tính suy đoán từ khuôn mặt.
4. Cho phép xem, sửa, rút đồng ý và xóa dữ liệu theo quy trình được xác định.

## Giai đoạn 5 — Đánh giá, bảo mật và hoàn thiện

- Đo độ chính xác/FPS trong các góc nhìn, điều kiện sáng, mật độ và mức che khuất thực tế.
- Rà soát quyền camera, xác thực người dùng, giới hạn truy cập mạng, sao lưu và thời hạn lưu dữ liệu.
- Công khai thông báo tại khu vực có camera; rà soát quy định bảo vệ dữ liệu cá nhân hiện hành trước khi dùng thực tế.
- Hoàn thiện sơ đồ Use Case, ERD, CRUD, tuần tự và báo cáo đúng phạm vi đã chạy.

## Nhận diện khuôn mặt — chỉ xem xét như nguyên mẫu riêng

Không nên dùng nhận diện khuôn mặt để mặc định phân loại khách mới/quen trong bản đầu. Đây là dữ liệu sinh trắc học, có thể nhận nhầm và cần cơ chế đồng ý, rút đồng ý, xóa dữ liệu, giới hạn lưu trữ và rà soát pháp lý riêng. Nếu vẫn nghiên cứu, chỉ làm với người tham gia tự nguyện và chưa dùng kết quả để quyết định ưu đãi thật. Phải kiểm tra license của **cả mã nguồn lẫn trọng số mô hình** trước khi triển khai thương mại.
