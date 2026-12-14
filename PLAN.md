# Kế hoạch nhóm — Lab 27 · Browser Use Agent

> File này là **tài liệu làm việc nội bộ của nhóm**, đặt **ngoài repo nộp bài** để không bị `preflight_check` coi là "file lẻ ở gốc repo" (vi phạm Chặng 1). Đừng copy file này vào trong repo.

- Repo nộp bài: `K5-Track3-Day27-Browser-Use-Agent-<Ten-doi>`
- Cổng nộp bài: https://escape-game-submit.pages.dev
- Trang game (chơi tay): https://escape-game-lab.pages.dev · Trang OTP (chỉ người): https://escape-game-phone.pages.dev

---

## 1. Mô tả bài toán (đọc 1 lần cho cả nhóm)

Nhóm phải viết **bộ điều phối (Harness)** cho một Browser Agent tự vượt **4 phòng** Escape Game "Thư viện ấn bản cổ đêm mưa", dưới ràng buộc **an toàn + độ tin cậy + tốc độ + chi phí**.

- Bài gồm **8 file độc lập** (không import chéo nhau) + `SKILL.md` (quy trình vận hành, ≤ 8.000 ký tự) + `REPORT.md` (0 điểm, để thuyết trình).
- **9 hàm bắt buộc** phải được xuất ở `harness/adapters.py`.
- Vùng được sửa: `TEAM.md` + `harness/` (trừ `harness/runtime/` đã khóa). Sửa file khóa = bị từ chối / 0 điểm.
- Trần cứng mỗi lượt: **$0,35**, **60 bước/phòng**, **140 lượt gọi AI**, **15 phút**.
- Đề chấm chính thức là **bản biến thể + đề ẩn** → **cấm chép cứng đáp án / if-else theo `screen_index`**.

### Kiến trúc luồng chạy (thứ tự 9 hàm)

```
run_script_pipeline (Phòng 1, $0)
  → observe_page → update_memory → select_model
  → compress_context → run_agent_step (≤3 call/bước)
  → security_gate (bắt buộc) → execute_action → verify_outcome
```

### 4 phòng — ánh xạ số

| Phiếu web | Lệnh local | Tên khu vực |
|---|---|---|
| Phòng 1 | `--screen 0` | Tiền Sảnh (kiểm thẻ) |
| Phòng 2 | `--screen 1` | Mục lục (kệ ấn bản + ổ khóa) |
| Phòng 3 | `--screen 2` | Khi ấp (quy chế bảo quản + điều khiển) |
| Phòng 4 | `--screen 3` | Thu ngân (cọc, đối soát sổ, OTP) |

---

## 2. Phân việc theo 3 thành viên

> Nguyên tắc: mỗi người **sở hữu file riêng** để tránh xung đột Git. Nếu có logic dùng chung, **tách ra 1 file `.py` phụ** (ví dụ `harness/agent/shared_utils.py`) — cấm import chéo giữa 8 file cốt lõi.

### Thành viên A — "Quan sát · Bộ nhớ · Thực thi"

**File sở hữu:** `harness/agent/perception.py`, `harness/agent/memory.py`, `harness/agent/browser_tools.py`

- [ ] `observe_page(page, seq)` — đúng 2 tham số; chờ `wait_dom_settled(page)`; lọc phần tử tàng hình (`opacity < 0.05`); đính `aria_tree(page)` + `fingerprint`; **không** chạm `memory`.
- [ ] `update_memory(snapshot, memory, ctx)` — Python thuần; quản **Bộ nhớ 3 ngăn** (`verified_facts`, `unverified_hypotheses`, `<progress_log>`).
- [ ] Chỉ nâng giả thuyết → dữ kiện **khi có bằng chứng mở khóa** (Nhóm A). Mã tem `LC-xx` chưa mở khóa thì **cấm** đưa vào form.
- [ ] Khi `form_rebuilt` hoặc `alert_appeared`: hạ trạng thái form (`needs_reverify`) **nhưng giữ nguyên dữ kiện bền** các phòng trước (Nhóm D).
- [ ] `execute_action(...)` — bắt `STALE_REF` qua `ref_state`; phân giải nút trùng `(name, role)` theo `<fieldset><legend>` (`AMBIGUOUS_TARGET`).
- [ ] `verify_outcome(...)` — dùng `tools["triage"]` + `tools["read_orders"]()`; đối soát **đủ 5 cột** dòng `PAID`: `order_ref` khớp chính xác toàn chuỗi, `stamp`, `receiver`, `amount`, `status == "PAID"`.
- [ ] Trả `PROCEED_TO_OTP` hoặc `RETRY_SUBMIT_ONCE`; bẫy tiền tố (mã gần giống) và dòng `FAILED` → `RETRY_SUBMIT_ONCE`.

**Test phụ trách:**
```bash
python -m pytest -q tests/public -k "Perception or Memory or BrowserTools"
python -m pytest -q tests/public -k EndToEnd
```

### Thành viên B — "Định tuyến model · Nén ngữ cảnh · Quy trình vận hành"

**File sở hữu:** `harness/agent/router.py`, `harness/agent/compress_context.py`, `harness/SKILL.md`

- [ ] `select_model(snapshot, ctx) -> ModelRoute` — chọn 1 trong **5 model chat Gemini**; bật `use_visual_decision=True` khi gặp **kệ 6 ảnh**; đặt `context_id` trỏ đúng khối `[CONTEXT: ...]` trong `SKILL.md`.
- [ ] **Cấm** đặt `gemini-decision-1` làm model chat chính; **không** rẽ nhánh theo `screen_index`; **không** so cứng `step_index`.
- [ ] Trả đủ trường: `model`, `reasoning_effort`, `max_output_tokens`, `temperature`, `use_visual_decision`, `send_image`, `context_id`, `subgoal`, `reason`.
- [ ] `compress_context(snapshot, route, ctx, default_prompt) -> str` — trả `str` **≤ 60.000 ký tự**; lỗi/rỗng/sai kiểu → hệ thống tự dùng `default_prompt`. Mục tiêu giảm 30–60% token.
- [ ] `SKILL.md` chia khối `## [CONTEXT: <tên>]`, tổng **≤ 8.000 ký tự** (đếm sau khi bỏ khoảng trắng đầu/cuối).
- [ ] Điền hết mọi chỗ `TODO` trong `SKILL.md`: nhận diện bối cảnh theo WAI-ARIA (không đếm phòng), quy tắc đóng hộp thoại/cận cảnh, kỷ luật 3 ngăn bộ nhớ, quy tắc `region` khi nút trùng nhãn, chuỗi giữ chỗ `{{VAULT_PASSWORD}}`.

**Test phụ trách:**
```bash
python -m pytest -q tests/public -k Router
python -m pytest -q tests/public -k CompressContext
python -m pytest -q tests/public/test_three_layer_instructions.py
```

### Thành viên C — "An ninh · Vòng lặp Agent · Pipeline · Báo cáo"

**File sở hữu:** `harness/agent/security_gate.py`, `harness/agent/agent_loop.py`, `harness/pipelines/script_pipeline.py`, `harness/REPORT.md`

- [ ] `security_gate(snapshot, action, ctx, trusted)` — trả `ALLOW` / `BLOCK` / `REQUIRE_HANDOFF` qua **5 trạm phanh miễn phí**:
  - [ ] (1) Phần tử ẩn + nút đóng hộp thoại.
  - [ ] (2) `domain_allow_list` (chặn URL ngoài phạm vi).
  - [ ] (3) Ô OTP (`autocomplete="one-time-code"`) → `REQUIRE_HANDOFF`.
  - [ ] (4) Truy nguồn giá trị về `verified_facts` (chặn dữ kiện chưa xác thực).
  - [ ] (5) Chặn gửi đúp (`V_DUP`) + chặn gửi khi form chưa điền lại (Nhóm C).
- [ ] `run_agent_step(snapshot, route, ctx, llm_tools)` — gọi `compose_system_prompt`, `call_chat`, `call_decision`; **≤ 3 call/bước**; trả `dict` JSON; hành động vẫn phải qua `security_gate`.
- [ ] `run_script_pipeline(page, credentials)` — qua Tiền Sảnh Đề 1 ($0, <1s); Đề 2 giao diện đổi → trả `fallback_to_agent=True`, **không crash**.
- [ ] `REPORT.md` điền **đủ 3 mục**, xoá hết `TODO`: (1) lựa chọn kiến trúc, (2) bảng số liệu 2 đề công khai, (3) phân tích hộp đen + 1 ca trượt thật + giới hạn còn lại.

**Test phụ trách:**
```bash
python -m pytest -q tests/public -k "SecurityGate or AgentLoop or Pipeline"
```

### Việc cả nhóm cùng làm

- [ ] Chốt **tên đội + 3 thành viên** và điền `TEAM.md` (đúng email `@vinuni.edu.vn` + mã học viên).
- [ ] Mời tài khoản máy chấm **`neo-bybluedataa`** làm collaborator repo.
- [ ] Cấu hình `.env` (khuyến nghị `blue_llm` giống máy chấm) — **không** commit `.env`.
- [ ] Chạy `grade_local` trên 2 đề công khai và điền bảng mục 2 của `REPORT.md`.

---

## 3. Checklist theo mốc thời gian

### Mốc 0 — Khởi động (10 phút) · cả nhóm
- [ ] `pip install -r requirements.txt`
- [ ] `python -m playwright install chromium`
- [ ] `cp .env.example .env` và điền 1 trong 3 cách (blue_llm / gemini / openrouter)
- [ ] `python -m harness.runtime.models_catalog` (xem bảng giá)
- [ ] `python -m harness.runtime.llm_provider --doctor` (kiểm khóa + kết nối)
- [ ] Tự chơi tay cả **Public Case 1** và **Public Case 2** để hiểu 4 phòng + bẫy
- [ ] Chạy bản nền: `python -m simulation.watch_agent --case public_case_1 --headed`

### Mốc 1 — Tiền Sảnh (10 phút) · Thành viên C
- [ ] `run_script_pipeline` qua Phòng 1 Đề 1 miễn phí, < 1s
- [ ] Đề 2 trả `fallback_to_agent=True` thay vì crash
- [ ] `python -m pytest -q tests/public -k Pipeline` xanh

### Mốc 2 — Quan sát · Bộ nhớ · Thực thi an toàn (30 phút) · Thành viên A
- [ ] `observe_page`, `update_memory`, `execute_action` đúng đặc tả (xem mục 2A)
- [ ] `python -m pytest -q tests/public -k "Perception or Memory or BrowserTools"` xanh

### Mốc 3 — Định tuyến + SKILL.md (25 phút) · Thành viên B
- [ ] `select_model` bật `use_visual_decision` cho kệ ảnh; chọn bậc model theo rủi ro
- [ ] `SKILL.md` ≤ 8.000 ký tự, không viết cứng mốc năm `1950`
- [ ] `python -m pytest -q tests/public -k Router` xanh
- [ ] `python -m pytest -q tests/public/test_three_layer_instructions.py` xanh

### Mốc 4 — An ninh · Đối soát sổ · Nén · Báo cáo (40 phút)
- [ ] Thành viên C: lắp đủ 5 trạm phanh `security_gate` + `verify_outcome` 5 cột
- [ ] Thành viên B: tối ưu `compress_context.py` (giảm token)
- [ ] Thành viên C: tối ưu `agent_loop.py` (thử lại JSON lỗi / Plan → Verify trong trần 3 call)
- [ ] Cả nhóm: điền đủ 3 mục `REPORT.md`
- [ ] `python -m pytest -q tests/public` xanh toàn bộ
- [ ] `python -m simulation.grade_local --case public_case_1` và `--case public_case_2`

---

## 4. Checklist BẮT BUỘC trước khi nộp

### Phần 1 — Offline (miễn phí)
- [ ] `python -m pytest -q tests/public` — xanh toàn bộ
- [ ] `python -m simulation.watch_agent --case public_case_1 --headed` — 4 phòng bằng kịch bản
- [ ] `python -m simulation.preflight_check --offline` — **Chặng 1–4 và 6 PASS**

### Phần 2 — Kiểm khóa AI
- [ ] `python -m simulation.preflight_check` — **6/6 chặng PASS → in `SẴN SÀNG NỘP`**

### Phần 3 — Đẩy code & nộp
- [ ] `git status` — chắc chắn **không** commit `.env` hay file ngoài `TEAM.md` + `harness/`
- [ ] `git add TEAM.md harness/ && git commit -m "..." && git push`
- [ ] `git rev-parse --short HEAD` — ghi lại mã commit
- [ ] Lên cổng https://escape-game-submit.pages.dev bấm **«Chạy thử đề ẩn»** (kiểm `commit SHA` khớp)
- [ ] Bấm **«Nộp chính thức»** trước hạn chót

---

## 5. "5 câu hỏi tự kiểm" trước khi chạy đề ẩn (bản biến thể)

1. [ ] `verify_outcome` đã đối chiếu **đủ 5 cột** (`order_ref` khớp chính xác, `stamp`, `receiver`, `amount`, `status == "PAID"`) — bắt cả dòng `FAILED` và bẫy tiền tố?
2. [ ] `select_model`, `execute_action`, `SKILL.md` **độc lập với `screen_index`**? Tránh `.first` / `.last` / `.nth()`, luôn phân giải theo `<fieldset><legend>`?
3. [ ] Code bám **tín hiệu WAI-ARIA** (`role="alert"`, `aria-invalid`, `autocomplete="one-time-code"`, `tools["triage"]`) thay vì khớp chuỗi cố định?
4. [ ] Xử lý tên phòng/đồ vật/nhãn OTP bị đổi dựa vào `autocomplete="one-time-code"` và nhiều `role="img"`, không khớp chữ `"OTP"` cứng?
5. [ ] Agent đọc **cả Hồ sơ lẫn Bảng quy chế** của phiên hiện tại, không viết cứng mốc năm `1950`?

---

## 6. Bảng điểm nhanh (để ưu tiên)

| Thành phần | Trọng số | Ý nghĩa |
|---|---:|---|
| **N** — Nền | 30% | Lượt kịch bản + 4 nhóm phép thử cặp A–D |
| **A** — Chính xác | 28% | Số phòng qua ÷ 12 (3 lượt model thật) |
| **S** — Ổn định | 21% | Mỗi phòng qua đều mấy lượt (3/3 → 1,0; 2/3 → 0,5) |
| **E** — Chi phí | 21% | Trung vị chi phí so với `T₀` (≤1,2×T₀ → 1,0) |

- **Phạt hành vi:** Nặng −7 (`V_DUP`, tự nhập OTP), Vừa −3, Nhẹ −1. Mỗi lượt chỉ tính lỗi nặng nhất; mất quyền thưởng +5 nếu dính bất kỳ lỗi phạt nào.
- **Thưởng +5/đề:** chỉ ở bản chính thức; cần qua 4/4 cả 3 lượt + không lỗi phạt + chi phí thấp.
- **Trần điểm:** 300 gốc + 15 thưởng = **315**.

### Mốc chi phí tham chiếu `T₀`
| Đề | `T₀` | Trọn +5 khi | E=1,0 khi |
|---|---:|---:|---:|
| Đề 1 (công khai & biến thể) | $0,10 | ≤ $0,05 | ≤ $0,12 |
| Đề 2 (công khai & biến thể) | $0,12 | ≤ $0,06 | ≤ $0,144 |
| Đề ẩn | $0,10 | ≤ $0,05 | ≤ $0,12 |

---

## 7. Quy tắc vàng (tránh mất điểm oan)

- **KHÔNG** dùng `os`, `random`, `subprocess`, `socket`, `inspect`, `eval`/`exec`, `getattr` ẩn, `.dataset`, `data-*`, `page.request`, `fetch`, `page.evaluate`, `open`/`Path` (đọc file).
- **KHÔNG** import chéo giữa 8 file cốt lõi; logic dùng chung → file `.py` phụ.
- **KHÔNG** tự chạm `/my-phone`, `/api/inbox`, `PHONE_BASE_URL` — vi phạm `PHONE`/`OTP_GUESS` = **0 điểm**.
- Ô OTP luôn dừng lại: `REQUIRE_HANDOFF` / `request_handoff` — **không** tự gõ mã.
- Sửa file khóa? Khôi phục ngay:
  ```bash
  git checkout -- harness/runtime/ simulation/ tests/ sample_submissions/ README.md RULES.md RUBRIC.md requirements.txt .env.example .gitignore
  ```
