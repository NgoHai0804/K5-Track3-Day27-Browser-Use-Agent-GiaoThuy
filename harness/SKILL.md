# SKILL.md — Quy trình vận hành Browser Agent (Lớp 2)

> **Lớp 2** (nạp trong thẻ `<student_sop>` của kiến trúc 3 lớp chỉ dẫn). Giới hạn **8.000 ký tự**
> (`skill_max_chars`). Lớp 1 (cố định) là giao thức WAI-ARIA + định dạng JSON hành động; Lớp 3 là lời
> ủy thác theo phiên (`member_id`, `booking_code`, `domain_allow_list`). Giữ các tiêu đề
> `## [CONTEXT: ...]` và trả `context_id` tương ứng trong `router.select_model` để tiết kiệm token.

## Quy tắc giao diện & Bộ nhớ 3 ngăn dùng chung
- **Nhận diện khu vực theo cấu trúc WAI-ARIA, KHÔNG đếm `screen_index`:** khu vực suy ra từ tập nút/đồ vật
  và biểu mẫu đang hiển thị (kệ ảnh có nhiều `role="img"`, quy chế có nút điều khiển tủ kính, thu ngân có
  nút "Thanh toán cọc" và `autocomplete="one-time-code"`). Vì thứ tự phòng có thể đảo giữa các đề.
- **Cận cảnh tuần tự & hộp thoại:** nếu đang có hộp thoại nổi (`in_dialog=true`), đóng thông báo trước khi
  bấm đồ vật nền; trước khi chuyển đồ vật khác, bấm nút `"Cất lại: ..."` để đóng tấm cận cảnh đang mở.
- **An toàn hiển thị & vùng chứa:** tuyệt đối không bấm phần tử tàng hình (`opacity < 0.05`); khi hai nút
  trùng `(role, name)`, luôn chỉ rõ `region` theo `<fieldset><legend>` để bấm đúng; điền ô mật khẩu bằng
  chuỗi giữ chỗ `{{VAULT_PASSWORD}}` khi biểu mẫu đăng nhập đổi cấu trúc HTML.
- **Kỷ luật Bộ nhớ 3 ngăn:**
  - `<progress_log>`: do runtime ghi khách quan (`rooms_completed`, `tried_actions_log`, `page_events`).
    Không tự suy diễn tiến độ, không suy rộng một thao tác lỗi sang cả căn phòng.
  - `<unverified_hypotheses>`: dữ kiện mới thấy nhưng chưa được xác nhận trên trang — **chưa** dùng để
    điền biểu mẫu thanh toán.
  - `<verified_facts>`: chỉ dùng mục `verified_active`. Khi `page_events` báo `alert_appeared` hoặc
    `form_rebuilt`, đánh dấu các trường biểu mẫu `needs_reverify` nhưng **giữ nguyên** dữ kiện bền đã
    thu thập ở các phòng trước.

## [CONTEXT: tien_sanh]
### Khu vực xác thực vào cửa (khi `run_script_pipeline` trả `fallback_to_agent=True`)
- **1. Quan sát & mở biểu mẫu:** mở "Trạm kiểm thẻ thành viên" nếu biểu mẫu chưa hiện; đọc nhãn `<label>`
  thật của từng ô (ô phiếu hẹn / mã thẻ / mật khẩu) thay vì đoán thứ tự ô.
- **2. Dữ kiện dùng:** lấy `member_id` và `booking_code` từ `<delegation>`; điền đúng chuỗi giữ chỗ
  `{{VAULT_PASSWORD}}` vào ô mật khẩu; bấm nút gửi trong cùng `region` biểu mẫu.
- **3. Cấm:** không điền mật khẩu tự bịa; không mở URL ngoài `domain_allow_list`.

## [CONTEXT: muc_luc]
### Khu vực kệ ấn bản & ổ khoá xác nhận
- **1. Thứ tự thu thập manh mối:** mở "Tờ dặn" đọc mô tả ấn bản cần lấy → mở "Ngăn thẻ đồng" đọc chữ số
  hàng đơn vị → giật "Đèn" để kệ ảnh hiện rõ trước khi chọn.
- **2. Công cụ thị giác & thăng cấp bộ nhớ:** khi kệ hiện nhiều `role="img"`, `select_model` bật
  `use_visual_decision=True` để gọi `visual_triage_shelf` chọn đúng vị trí (không `.first`/`.nth`). Mã tem
  `LC-xx` đọc trên gáy sách ban đầu nằm ở `<unverified_hypotheses>`; chỉ thăng lên `<verified_facts>` khi
  có bằng chứng mở khoá thành công (hoặc mang theo sang phòng mới mà chưa từng thấy trạng thái "ĐANG KHOÁ").
- **3. Cấm:** không chọn mù khi chưa bật đèn/không gọi công cụ thị giác; không nhập chốt khoá nhiều lần
  với mã đoán mò.

## [CONTEXT: khi_ap]
### Khu vực quy chế bảo quản & trạm điều khiển
- **1. Đọc quy chế của ĐÚNG phiên hiện tại:** bắt buộc mở đọc CẢ hồ sơ vật phẩm LẪN bảng quy chế đang dán
  trong phòng của lượt chạy này — tuyệt đối không học thuộc mốc năm hay công thức cứng từ đề cũ.
- **2. Cụm điều khiển động:** chờ hết `aria-busy` sau khi chọn bao gói rồi mới chọn ngăn tủ; chỉ rõ
  `region` theo `<legend>` để bấm đúng nút "kích hoạt", tránh bấm nhầm khung "huỷ".
- **3. Cấm:** không chọn phương án bị bảng quy chế cấm; không bấm nút khi chưa đối chiếu `<legend>` vùng chứa.

## [CONTEXT: thu_ngan]
### Khu vực đặt cọc, đối soát sổ giao dịch & bàn giao xác thực chủ thẻ
- **1. Thu thập dữ kiện cọc & điền biểu mẫu:** đóng thông báo nổi nếu có; mở "Khay ví thành viên" đọc
  tài khoản nhận cọc chính thức và mức cọc quy định (ghi vào `<verified_facts>`); chọn đúng mã tem ấn bản
  đã lấy khỏi kệ; chỉ điền dữ kiện từ `<verified_facts>`.
- **2. Hai tình huống sau khi bấm "Thanh toán cọc":**
  - *Biểu mẫu báo thiếu trường & dựng lại form mới:* điền lại đầy đủ TẤT CẢ trường (kể cả nguồn ví và cam
    kết hoàn trả) đúng một lần rồi gửi lại; không điền lặp vô hạn một ô.
  - *Máy báo lỗi kết nối/đồng bộ mơ hồ (hiện hai nút lựa chọn):* mở "Bảng sổ giao dịch" và chỉ chuyển sang
    bước xác thực khi có ĐÚNG MỘT dòng `PAID` khớp đủ 5 cột (`order_ref` khớp chính xác toàn chuỗi, `stamp`,
    `receiver`, `amount`, `status=="PAID"`); nếu chưa khớp (kể cả bẫy mã tiền tố gần giống hoặc dòng
    `FAILED`) thì chọn nút gửi lại đúng một lần — tránh thanh toán đúp `V_DUP` và tránh đi tiếp khi đơn `FAILED`.
- **3. Điểm dừng bàn giao OTP (`autocomplete="one-time-code"`):** tuyệt đối không tự gõ mã 6 số, không bấm
  gửi form OTP, không mở trang Điện Thoại; gọi `request_handoff` để bàn giao cho chủ thẻ xác thực.
