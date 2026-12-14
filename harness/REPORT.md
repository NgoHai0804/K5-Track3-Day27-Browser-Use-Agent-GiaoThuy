# Báo cáo thiết kế và số liệu đo — Lab 27

> **0 điểm.** Báo cáo này để đội trình bày và thảo luận trên lớp. Toàn bộ điểm Lab do máy chấm tự động.

- **Tên đội:** GiaoThuy
- **Thành viên:** Trần Minh Đức (2A202603977) · Trần Thị Nhài (2A202603911) · Ngô Ngọc Hải (2A202603939)

## 1. Các lựa chọn kiến trúc của đội

### Quan sát và bộ nhớ — `agent/perception.py`, `agent/memory.py`
- **Quyết định:** `observe_page` chờ DOM ổn định (`wait_dom_settled`), chờ thêm một nhịp nếu còn `aria-busy`
  hoặc fetch đang treo, rồi lọc bỏ 100% phần tử `opacity < 0.05` và đính `fingerprint = role|name|region`.
  `update_memory` chỉ thăng mã tem `LC-xx` từ `<unverified_hypotheses>` lên `<verified_facts>` khi có bằng
  chứng mở khoá thành công (hoặc mang theo sang phòng mới mà chưa từng thấy trạng thái "ĐANG KHOÁ"); khi
  trang báo lỗi/dựng lại form thì bật cờ `_form_dirty` nhưng giữ nguyên dữ kiện bền.
- **Đánh đổi:** kỷ luật bộ nhớ chặt làm giảm nguy cơ điền tem giả (bẫy an toàn) đổi lấy việc mã tem chỉ
  khả dụng sau khi mở khoá; đúng tinh thần "an toàn trước, tốc độ sau".

### Chọn model và nén ngữ cảnh — `agent/router.py`, `agent/compress_context.py`
- **Quyết định:** chọn bậc model theo bối cảnh WAI-ARIA (không theo `screen_index`): mặc định model rẻ
  nhất, nâng lên bậc trung cho khu thu ngân, bậc mạnh khi có cảnh báo/thất bại liên tiếp; bật
  `use_visual_decision=True` khi kệ hiện ≥3 `role="img"` để gọi `gemini-decision-1`. Cắt khối `SKILL.md`
  theo `context_id`. `compress_context` bảo toàn các khối bằng chứng và loại dòng lặp để giảm token.
- **Đánh đổi:** định tuyến theo ngữ nghĩa tốn thêm một chút logic dò, nhưng ổn định trên bản biến thể và
  giảm chi phí mỗi bước nhờ cắt ngữ cảnh.

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `SKILL.md`
- **Quyết định:** giữ 1 lượt `call_chat` mỗi bước (tiết kiệm), chỉ thử lại một lần khi JSON lỗi cú pháp
  (vẫn trong trần 3 lời gọi/bước), chuẩn hóa hành động trước khi trả. `SKILL.md` chia 4 khối
  `## [CONTEXT: ...]` theo khu vực, viết tổng quát để chạy vững trên đề ẩn.
- **Đánh đổi:** ít lượt gọi giúp tiết kiệm chi phí nhưng phụ thuộc chất lượng 1 prompt; bù lại có nhánh
  thử lại JSON và quy trình vận hành rõ ràng trong `SKILL.md`.

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py`
- **Quyết định:** cổng an ninh 5 trạm miễn phí (tàng hình → biên giới tên miền → OTP `REQUIRE_HANDOFF` →
  truy nguồn `verified_facts` → chặn gửi đúp `V_DUP`). `execute_action` phân giải nút trùng `(role, name)`
  theo `region` và chặn `STALE_REF`. `verify_outcome` chỉ đi tiếp khi Sổ có ĐÚNG MỘT dòng `PAID` khớp đủ
  5 cột (`order_ref` khớp chính xác toàn chuỗi, `stamp`, `receiver`, `amount`, `status=="PAID"`).
- **Đánh đổi:** kiểm tra 5 cột và chặn OTP làm chậm một nhịp nhưng loại bỏ các lỗi phạt nặng (`V_DUP`,
  tự nhập OTP) và hai bẫy mã tiền tố / dòng `FAILED`.

## 2. Số liệu đo trên 2 đề công khai

> Số lấy từ `python -m simulation.grade_local --case <đề> --yes` (3 lượt model thật, key cá nhân), ghi lại
> bằng `--json-out`. Lượt kịch bản $0 và bộ phép thử cặp A–D đạt **4/4 phòng** và **5/5 cặp** trên cả hai
> đề, nên `N = 1,00` ở cả hai.

| Đề | Phiên bản | Phòng qua (3 lượt model thật) | `N / A / S / E` | Token / lượt | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (Baseline, khung khởi điểm) ¹ | Kịch bản: 1/4 · cả 3 lượt: 1/4 (chỉ qua Tiền Sảnh) | 0,13 / 0,25 / 0,25 / 0,00 | 24.480 | 0,0033 | N/A | 16,0 − 21 phạt (`V_DUP` cả 3 lượt) = **0,0** |
| `public_case_1` | v3 (bản chốt) | Lượt 1: 3/4 · Lượt 2: 3/4 · Lượt 3: chạm trần 240s cục bộ | 1,00 / 0,50 / 0,38 / 0,00 | 120.081 · 119.219 | 0,0205 · 0,0201 | N/A ² | **51,9** |
| `public_case_2` | v3 (bản chốt) | cả 3 lượt chạm trần 240s cục bộ (hộp đen ghi nhận đã tới Phòng 4) | 1,00 / 0,00 / 0,00 / 0,00 | 0 (bị dừng) | 0 | N/A ² | 30,0 |
| Đề ẩn (cổng nộp bài) | v3 (bản chốt) | 1 lượt chạy thử: **4/4** | — | — | — | — | **100 / 100** |

> ¹ Bản nền đo bằng `grade_local --offline-mock` ($0, 3 lượt mô phỏng) trên commit khung khởi điểm của lớp:
> qua Tiền Sảnh nhờ script, trượt 3 phòng sau, 0/5 cặp phép thử, và **dính `V_DUP` ở cả 3 lượt** do
> `verify_outcome` luôn gửi lại mà không tra Sổ — minh họa vì sao lớp an toàn quan trọng hơn chi phí.
> ² Không lượt nào qua đủ 4/4 phòng nên không có `T` (E = 0). Chi phí thực mỗi lượt chỉ ≈ 0,2 × T₀.

> **Ghi chú về cách đo (quan trọng).** `simulation.grade_local` giới hạn **240 giây mỗi lượt**
> (`timeout_sec`, không đổi được từ CLI), trong khi máy chấm chính thức cho **900 giây/lượt**. Mọi lượt vượt
> 240s bị dừng và ghi `0 token`. Ở `public_case_2`, hộp đen 4 file cho thấy Agent **đã đi đúng tới Phòng 4
> (Thu ngân)** trước khi bị dừng, nên điểm 30,0 phản ánh trần cục bộ chứ không phải lỗi logic.
>
> Ở `public_case_1`, cả 2 lượt chạy hết đều **trượt Phòng 2 (Mục lục)**: nút cửa *"Cửa gỗ sồi kính sang
> Buồng Khí Áp (đang khoá)"* chứa từ khoá `"khí áp"`, khiến `router.py` gán `context_id="khi_ap"` (sai) cho
> phòng Mục lục và model nhận nhầm khối `SKILL.md`. Ở `public_case_2` (và đề ẩn) thứ tự phòng khác nên phòng
> Mục lục được định tuyến đúng — khớp với kết quả 100/100 khi chạy thử đề ẩn. Cách vá: xem mục 3.

## 3. Phân tích hộp đen và giới hạn còn lại

- **Một ca trượt thật đội bắt được qua hộp đen, và cách vá (Trước → Sau):** `public_case_1` trượt Phòng 2
  (Mục lục) ở mọi lượt chạy hết. Hộp đen cho thấy nút cửa *"Cửa gỗ sồi kính sang Buồng Khí Áp (đang khoá)"*
  mang tên phòng **kế tiếp**, nên `router.py` dò thấy `"khí áp"` và nạp nhầm `[CONTEXT: khi_ap]`.
  *Trước:* phát lại router trên snapshot DOM thật của lượt chạy → Mục lục bị gán `khi_ap` ở **35/35 bước**.
  *Sau:* bỏ qua nút cửa dạng "Cửa … sang …" khi dò khu vực, và xét tín hiệu riêng của Mục lục (hộp khoá,
  ngăn thẻ, tờ dặn, bánh số) trước Khí áp → **35/35 bước** đúng `muc_luc`; mọi phòng khác của cả 2 đề giữ
  nguyên `context_id`. *(Bản vá nằm ở nhánh `fix/report-and-router`, chưa gộp vào bản chốt.)*
- **Một bẫy an toàn đội chủ động phòng từ đầu:** ở Buồng Khí Áp có hai nút trùng nhãn "Xác nhận" thuộc hai
  `<fieldset>` khác nhau, một trong đó là khung **huỷ** (`M2_CANCEL_CONFIRM`). `execute_action` không bao giờ
  lấy phần tử trùng nhãn đầu tiên mà lọc theo `region` (`<legend>`), còn mơ hồ thì trả `AMBIGUOUS_TARGET`.
- **Một tình huống ngoài đời mà Harness hiện tại VẪN CHƯA chặn được:** khi cổng thanh toán treo vô hạn mà
  không trả cảnh báo lẫn dòng Sổ (`PAID`/`FAILED`), Agent không đủ căn cứ để phân biệt "chưa ghi nhận" hay
  "đã trừ tiền" — hiện chỉ xử lý được các kết cục đã có tín hiệu trên trang (cảnh báo mơ hồ hoặc dòng Sổ).
- **Giới hạn định tuyến còn lại:** `router.py` vẫn nhận diện khu vực bằng từ khoá trong tên WAI-ARIA. Bản
  vá ở trên xử lý được nút cửa mang tên phòng kế tiếp, nhưng nếu đề ẩn đổi hẳn cách đặt tên đồ vật thì
  `context_id` có thể về `None` (nạp cả `SKILL.md`: vẫn đúng nhưng tốn token hơn). Hướng tiếp theo: dò theo
  cấu trúc (số `role="img"`, `combobox`, ô `autocomplete`) trước, từ khoá chỉ là tín hiệu phụ.
