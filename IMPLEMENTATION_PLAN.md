# Kế hoạch Triển khai Chi tiết: Hệ thống Phân tích Dữ liệu & Gợi ý Đầu tư Chứng khoán Việt Nam

> **Thư mục dự án:** `D:\DataEngineer\vn-stock-adcisory-system`  
> **Ngôn ngữ & Runtime:** Python 3.10+  
> **Mục tiêu:** Xây dựng hệ thống định lượng (Quant) hoàn chỉnh hỗ trợ thu thập dữ liệu, phân tích kỹ thuật & cơ bản, chấm điểm cổ phiếu, quản trị rủi ro, kiểm thử quá khứ (backtest) và hiển thị trực quan trên Dashboard tương tác cho thị trường chứng khoán Việt Nam (HOSE, HNX, UPCOM).

---

## 1. Kiến trúc Tổng thể & Cấu trúc Thư mục (Cloud-Ready, Free Deploy)

Vì hệ thống sẽ được **push lên GitHub và deploy trên các nền tảng miễn phí** (như Streamlit Community Cloud, Render, Hugging Face Spaces), kiến trúc được thiết kế theo hướng **Stateless App + Persistent Cloud DB + Automated GitHub Actions** để tránh mất dữ liệu khi container sleep/restart (ephemeral filesystem).

### 1.1. Luồng dữ liệu & Vận hành trên Cloud Free

```mermaid
flowchart TB
    subgraph CI_CD["GitHub Actions (Miễn phí)"]
        GHA["Cronjob 15:45 ICT (T2-T6)\nsrc/data_loader.py"]
    end

    API["vnstock3 API\n(VCI / TCBS)"] -->|"Incremental Fetch\n+ Retry/Rate-limit"| GHA
    GHA -->|"Upsert OHLCV + BCTC"| DB[("Cloud PostgreSQL Free\n(Neon / Supabase)\n[Fallback: SQLite]")]

    subgraph App_Host["Streamlit Community Cloud / HF Spaces (Free)"]
        APP["app.py\n(Streamlit + Plotly)"]
        ENGINE["src/analyzer.py\nsrc/recommender.py\nsrc/backtester.py"]
        APP <--> ENGINE
    end

    DB <-->|"Đọc tức thì qua\nDATABASE_URL"| ENGINE
    USER["Người dùng (Browser)"] <--> APP
```

### 1.2. Cấu trúc thư mục dự án (`D:\UpBase\Draft\ck-project`)

```text
ck-project/
├── .github/
│   └── workflows/
│       ├── ci.yml                  # Tự động chạy pytest khi git push
│       └── daily_update.yml        # Cronjob 15:45 ICT (T2-T6) cập nhật dữ liệu vào Cloud DB
├── .streamlit/
│   ├── config.toml                 # Cấu hình giao diện & server Streamlit
│   └── secrets.toml.example        # Mẫu biến môi trường (DATABASE_URL) để dán vào Cloud Secrets
├── .gitignore                      # Bỏ qua .env, secrets.toml, *.db, __pycache__
├── packages.txt                    # (Tùy chọn) Thư viện OS cho Streamlit Cloud
├── runtime.txt                     # Khóa phiên bản Python (VD: python-3.11) tránh lỗi build
├── requirements.txt                # Danh sách thư viện Python (pin version ổn định)
├── app.py                          # Module 5: Streamlit Interactive Dashboard (3 Tabs)
├── api.py                          # (Tùy chọn) FastAPI Backend nếu deploy riêng lên Render
├── config.py                       # Cấu hình tập trung (đọc DATABASE_URL từ env/st.secrets)
├── README.md                       # Hướng dẫn push Git & deploy lên Streamlit Cloud / Neon
├── src/
│   ├── __init__.py
│   ├── database.py                 # SQLAlchemy Engine: hỗ trợ PostgreSQL (Cloud) & SQLite (Fallback)
│   ├── data_loader.py              # Module 1: Lấy dữ liệu vnstock3, incremental update & retry
│   ├── analyzer.py                 # Module 2: Tính chỉ báo kỹ thuật & chấm lọc cơ bản
│   ├── recommender.py              # Module 3: Chấm điểm 0-100, sinh tín hiệu & Entry/SL/TP
│   └── backtester.py               # Module 4: Backtest chiến lược & so sánh VN-Index
└── tests/
    ├── test_data_loader.py
    ├── test_analyzer.py
    ├── test_recommender.py
    └── test_backtester.py
```

---

## 2. Thiết kế Cơ sở Dữ liệu (`src/database.py`)

> [!IMPORTANT]
> **Tại sao không chỉ dùng file SQLite trên nền tảng Free?**
> Streamlit Community Cloud, Render Free hay Hugging Face Spaces đều dùng **ephemeral storage** — file `market_data.db` sẽ bị xóa sạch mỗi khi app sleep hoặc redeploy.
> **Giải pháp:** Dùng **SQLAlchemy** để code chạy được trên cả **PostgreSQL Free Tier (Neon.tech hoặc Supabase — 500MB miễn phí, không cần thẻ)** khi deploy, và tự động fallback về SQLite nếu không có `DATABASE_URL`.

### Schema thiết kế

1. **Bảng `stocks` (Danh mục mã cổ phiếu):**
   - `symbol` (`TEXT PRIMARY KEY`): Mã CK (VD: `FPT`, `VCB`, `HPG`, `VNINDEX`)
   - `exchange` (`TEXT`): Sàn (`HOSE`, `HNX`, `UPCOM`, `INDEX`)
   - `is_vn30` (`INTEGER`): `1` nếu thuộc rổ VN30, `0` nếu không
   - `company_name` (`TEXT`): Tên doanh nghiệp
   - `industry` (`TEXT`): Ngành nghề (ICB)
   - `updated_at` (`TEXT`): Thời điểm cập nhật thông tin

2. **Bảng `daily_prices` (Dữ liệu giá lịch sử OHLCV):**
   - `symbol` (`TEXT`)
   - `date` (`TEXT` - format `YYYY-MM-DD`)
   - `open`, `high`, `low`, `close` (`REAL` - đơn vị nghìn VND, giá đã điều chỉnh chia tách)
   - `volume` (`INTEGER`)
   - `PRIMARY KEY (symbol, date)`
   - *Index:* `idx_daily_prices_date ON daily_prices(date)`

3. **Bảng `fundamentals` (Chỉ số tài chính theo quý):**
   - `symbol` (`TEXT`)
   - `year` (`INTEGER`), `quarter` (`INTEGER`)
   - `pe`, `pb`, `roe`, `roa`, `eps` (`REAL`)
   - `revenue`, `net_profit` (`REAL`)
   - `rev_growth_yoy`, `profit_growth_yoy` (`REAL` - tính theo % so với cùng kỳ năm trước)
   - `updated_at` (`TEXT`)
   - `PRIMARY KEY (symbol, year, quarter)`

4. **Bảng `recommendations_cache` (Lưu kết quả chấm điểm theo ngày):**
   - `symbol` (`TEXT`), `date` (`TEXT`)
   - `fundamental_score` (`REAL`), `technical_score` (`REAL`), `total_score` (`REAL`)
   - `signal` (`TEXT`: `STRONG BUY`, `BUY`, `HOLD`, `SELL`, `WARNING`)
   - `entry_low`, `entry_high`, `stop_loss`, `take_profit`, `rr_ratio` (`REAL`)
   - `PRIMARY KEY (symbol, date)`

---

## 3. Kế hoạch Triển khai Chi tiết theo Từng Phase

### Phase 1: Khởi tạo Môi trường & Cấu hình (`config.py`, `requirements.txt`, `src/database.py`)
- **Công việc:**
  1. Tạo `requirements.txt` với các thư viện chính:
     - `vnstock3` (hoặc `vnstock>=3.0.0`)
     - `pandas`, `numpy`, `pandas-ta`
     - `streamlit`, `plotly`
     - `tenacity` (xử lý retry)
     - `fastapi`, `uvicorn` (tùy chọn API)
     - `pytest` (kiểm thử)
  2. Tạo `config.py` chứa toàn bộ tham số có thể tinh chỉnh không cần sửa code logic:
     - Đường dẫn DB (`data/market_data.db`), nguồn dữ liệu mặc định (`VCI`, fallback `TCBS`).
     - Số ngày lịch sử tối thiểu cần lấy: **730 ngày (~2 năm)** để đảm bảo sau khi tính `SMA200` (mất ~200 phiên đầu) vẫn còn đủ **1 năm (~250 phiên)** cho Backtest.
     - Tham số chỉ báo kỹ thuật (`SMA`: 20, 50, 200; `EMA`: 12, 26; `RSI`: 14; `MACD`: 12, 26, 9; `BB`: 20, 2; `ATR`: 14).
     - Ngưỡng cơ bản (`ROE >= 15%`, `0 < PE <= 20`, tăng trưởng LNST > 0).
     - Trọng số chấm điểm (`Fundamental: 40%`, `Technical: 60%`) và thông số phí/thuế backtest VN.
  3. Cài đặt `src/database.py` với class `DatabaseManager` hỗ trợ `upsert` (insert or replace) theo batch bằng `executemany` / `pandas.to_sql`.

---

### Phase 2: Module 1 — Data Pipeline (`src/data_loader.py`)
- **Mục tiêu:** Tự động hóa thu thập dữ liệu chứng khoán Việt Nam ổn định, tránh bị chặn API (rate-limit).
- **Thiết kế chi tiết (`VnStockDataLoader`):**
  1. `sync_stock_list()`:
     - Gọi `vnstock3` lấy danh sách toàn bộ mã trên `HOSE`, `HNX`, `UPCOM` và danh sách mã rổ `VN30`.
     - Thêm mã `VNINDEX` vào danh sách theo dõi để làm benchmark.
  2. `update_daily_prices(symbols, lookback_days=730)`:
     - **Incremental Update:** Truy vấn `MAX(date)` của từng `symbol` trong bảng `daily_prices`.
       - Nếu chưa có dữ liệu: tải từ `today - lookback_days` đến `today`.
       - Nếu đã có: chỉ tải từ `max_date + 1 day` đến `today`. Bỏ qua nếu `max_date >= last_trading_day`.
     - Chuẩn hóa tên cột (`time` -> `date`, ép kiểu `float`/`int`), lọc bỏ dòng trùng lặp hoặc giá trị `<= 0`.
  3. `update_fundamentals(symbols)`:
     - Lấy dữ liệu BCTC / Financial Ratios 4-8 quý gần nhất (để tính được tăng trưởng YoY cho 4 quý gần nhất).
     - Trích xuất: `P/E`, `P/B`, `ROE`, `ROA`, `EPS`, `Doanh thu`, `LNST`.
     - Tính `rev_growth_yoy` và `profit_growth_yoy` cho 4 quý gần nhất.
     - Cache theo chu kỳ (chỉ cập nhật lại BCTC nếu `updated_at` quá 7 ngày hoặc có yêu cầu force refresh).
  4. **Error Handling & Rate-Limit:**
     - Sử dụng decorator `@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10))`.
     - Fallback cơ chế nguồn: thử `source='VCI'`, nếu lỗi/timeout chuyển sang `source='TCBS'`.
     - Thêm `time.sleep(0.3 - 0.5s)` giữa các request và hỗ trợ cập nhật theo nhóm (VD: ưu tiên VN30 trước, toàn thị trường chạy batch).

---

### Phase 3: Module 2 — Technical & Fundamental Analysis Engine (`src/analyzer.py`)
- **Mục tiêu:** Biến dữ liệu thô thành các chỉ báo kỹ thuật chuẩn xác và điểm đánh giá sức khỏe tài chính.
- **Thiết kế chi tiết (`StockAnalyzer`):**
  1. **Phân tích kỹ thuật (`compute_technical_indicators(df)`):**
     - Input: DataFrame OHLCV sắp xếp tăng dần theo `date`.
     - Tính toán:
       - **Xu hướng:** `SMA_20`, `SMA_50`, `SMA_200`, `EMA_12`, `EMA_26`.
       - **Động lượng:** `RSI_14`, `MACD_12_26_9` (`MACD`, `MACD_signal`, `MACD_hist`).
       - **Biến động & Dòng tiền:** `BB_upper`, `BB_middle`, `BB_lower` (20, 2); `ATR_14`; `Vol_MA20`; `Vol_Ratio = Volume / Vol_MA20`.
     - Tính thêm các cờ trạng thái (Boolean flags) phục vụ chấm điểm & phát hiện phân kỳ:
       - `macd_cross_up`: MACD cắt lên Signal trong 1-3 phiên gần nhất.
       - `rsi_bearish_divergence`: Giá tạo đỉnh mới cao hơn trong 14 phiên nhưng RSI tạo đỉnh thấp hơn (cảnh báo phân kỳ âm).
       - `support_20d`: Giá thấp nhất (`Low.rolling(20).min()`).
  2. **Phân tích cơ bản (`evaluate_fundamental(fund_df)`):**
     - Kiểm tra điều kiện lọc cốt lõi:
       - Doanh nghiệp có lãi: `EPS > 0` và `LNST 4 quý gần nhất > 0`.
       - Hiệu quả sinh lời: `ROE >= 15%`.
       - Định giá hợp lý: `0 < P/E <= 20` (và xem xét `P/B`).
       - Tăng trưởng: Tăng trưởng doanh thu hoặc LNST trung bình 4 quý gần nhất > 0.
     - Trả về dictionary các chỉ số mới nhất + cờ đánh giá từng tiêu chí (`is_profitable`, `good_roe`, `fair_valuation`, `positive_growth`).

---

### Phase 4: Module 3 — Scoring & Recommendation Engine (`src/recommender.py`)
- **Mục tiêu:** Chấm điểm tổng hợp (0 - 100), sinh tín hiệu giao dịch rõ ràng và tính toán bài toán quản trị rủi ro.
- **Thiết kế chi tiết (`StockRecommender`):**

#### 4.1. Thang điểm tổng hợp (0 - 100 điểm)
- **Điểm Cơ bản — Tối đa 40 điểm (40%):**
  - `ROE`: `>= 20%` (12đ), `15-20%` (9đ), `10-15%` (5đ), `< 10%` (0đ).
  - `Định giá (P/E & P/B)`: `0 < P/E <= 12` (10đ), `12 < P/E <= 20` (7đ), `P/E > 20` (2đ), `P/E <= 0` (0đ).
  - `Tăng trưởng LNST & Doanh thu 4 quý`: Cả hai dương & > 15% (12đ), dương vừa phải (8đ), chỉ một dương (4đ), âm (0đ).
  - `Lợi nhuận & ROA`: `EPS > 0` & `ROA > 5%` (6đ).
- **Điểm Kỹ thuật — Tối đa 60 điểm (60%):**
  - `Cấu trúc xu hướng` (20đ): `Close > SMA50 > SMA200` (20đ); `Close > SMA50` (12đ); `Close > SMA200` (8đ).
  - `Động lượng RSI(14)` (15đ): Trong vùng tích cực `45 <= RSI <= 65` (15đ); `65 < RSI <= 70` hoặc `40 <= RSI < 45` (8đ); Quá mua `> 70` hoặc quá yếu `< 35` (2đ).
  - `Tín hiệu MACD` (15đ): `MACD cắt lên Signal` hoặc `MACD > Signal & Histogram tăng` (15đ); `MACD > 0` (8đ).
  - `Dòng tiền (Volume)` (10đ): `Vol_Ratio >= 1.5` kèm nến tăng (10đ); `1.1 <= Vol_Ratio < 1.5` kèm nến tăng (6đ).

#### 4.2. Logic sinh tín hiệu (Signal Generation)
- **`STRONG BUY`:** Tổng điểm `>= 80` **VÀ** `Close > SMA50 > SMA200` **VÀ** `45 <= RSI <= 65` **VÀ** (`MACD > Signal`) **VÀ** `Vol_Ratio >= 1.5` **VÀ** cơ bản đạt chuẩn (`ROE >= 15%`, `P/E < 20`).
- **`BUY`:** Tổng điểm `65 - 79` (hoặc thỏa phần lớn tiêu chí xu hướng tăng + MACD tích cực + cơ bản không lỗ).
- **`SELL` / `WARNING`:** (Ưu tiên kiểm tra điều kiện rủi ro trước)
  - `SELL`: Giá đóng cửa gãy `SMA50` (hoặc gãy `SMA20` khi trước đó đang tăng) kèm `Vol_Ratio >= 1.3`.
  - `WARNING`: Có phân kỳ âm RSI (`rsi_bearish_divergence = True`) hoặc `Close < SMA20`.
- **`HOLD`:** Đang trong xu hướng tăng (`Close > SMA50`) nhưng chưa có điểm mua mới hoặc `RSI > 70` (quá mua), hoặc tổng điểm `50 - 64`.

#### 4.3. Quản trị rủi ro (Risk Management)
Áp dụng cho tín hiệu `STRONG BUY` / `BUY`:
- **Vùng giá mua (Entry Zone):** `[Close * 0.985, Close * 1.01]` (hoặc quanh `SMA20` nếu giá đang cách `SMA20` không quá 3%).
- **Cắt lỗ (Stop-Loss):**
  - Tính `SL_ATR = Entry_Mid - 2.0 * ATR(14)`
  - Tính `SL_Support = Support_20d * 0.985`
  - Chọn mức hợp lý: `Stop_Loss = max(SL_ATR, SL_Support)`, đồng thời giới hạn biên độ cắt lỗ tối đa không quá `-8%` so với `Entry_Mid` để kiểm soát drawdown.
- **Chốt lời (Take-Profit):**
  - Tính `Risk = Entry_Mid - Stop_Loss`
  - Đảm bảo tỷ lệ `R:R >= 1:2`: `Take_Profit = Entry_Mid + 2.0 * Risk` (có thể bổ sung TP2 ở `1:3`).

---

### Phase 5: Module 4 — Backtesting Engine (`src/backtester.py`)
- **Mục tiêu:** Kiểm thử hiệu quả chiến lược trên dữ liệu quá khứ 1 năm gần nhất, phản ánh sát thực tế giao dịch tại Việt Nam.
- **Thiết kế chi tiết (`StrategyBacktester`):**
  1. **Quy tắc mô phỏng (chống Look-ahead Bias & sát T+2.5):**
     - Tín hiệu phát sinh tại giá đóng cửa phiên `t` -> Khớp lệnh tại giá **Open phiên `t+1`**.
     - Quy định **T+2.5**: Cổ phiếu mua ở phiên `t+1` chỉ được phép bán sớm nhất từ phiên `t+3` trở đi.
     - Chi phí giao dịch: Phí mua `0.15%`, Phí bán + Thuế TNCN `0.25%`.
  2. **Điều kiện vào/ra lệnh trong Backtest:**
     - Mua (`Entry`): Khi xuất hiện tín hiệu `BUY` hoặc `STRONG BUY` (tính trên dữ liệu kỹ thuật tại thời điểm `t`, có thể lọc thêm điều kiện cơ bản hiện hành/lịch sử).
     - Bán (`Exit`): Khi chạm `Stop-Loss`, chạm `Take-Profit`, hoặc xuất hiện tín hiệu `SELL`.
  3. **Chỉ số đánh giá hiệu quả:**
     - `Total Return (%)` của chiến lược vs `VN-Index Buy & Hold (%)` trong cùng kỳ.
     - `Win Rate (%)` = Số lệnh thắng / Tổng số lệnh đóng.
     - `Max Drawdown (%)` = Mức sụt giảm tối đa từ đỉnh của Equity Curve.
     - `Profit Factor` = Tổng lợi nhuận gộp / Tổng lỗ gộp.
     - `Sharpe Ratio` (annualized, risk-free rate ~4%/năm).
  4. **Output:** Trả về `equity_curve` (DataFrame theo ngày), `trades_history` (DataFrame từng lệnh), và `metrics` (dict tổng hợp).

---

### Phase 6: Module 5 — Interactive Dashboard (`app.py`) & Optional API (`api.py`)
- **Mục tiêu:** Giao diện trực quan, mượt mà, sử dụng `st.cache_data` và `st.session_state` để không phải tính toán lại khi chuyển tab.
- **Thiết kế 3 Tabs chính trên `app.py`:**
  - **Sidebar chung:**
    - Chọn phạm vi quét: `VN30` (mặc định, nhanh) hoặc `Toàn thị trường (HOSE/HNX/UPCOM)`.
    - Nút **"Cập nhật dữ liệu mới nhất"** (gọi `data_loader` incremental update kèm thanh tiến trình `st.progress`).
    - Bộ lọc nhanh: Điểm tối thiểu, Tín hiệu (`STRONG BUY`, `BUY`, `HOLD`, `SELL`).
  - **Tab 1: Market Overview & Top Picks**
    - Thẻ tổng quan thị trường: Điểm số & % thay đổi của `VNINDEX`, số mã `STRONG BUY / BUY`, số mã `WARNING / SELL`.
    - Bảng xếp hạng Top Picks (sắp xếp theo `Total Score` giảm dần) hiển thị: Mã CK, Giá hiện tại, Điểm Cơ bản, Điểm Kỹ thuật, Tổng điểm, Tín hiệu (badge màu), Vùng mua, Stop-Loss, Take-Profit, Tỷ lệ R:R.
  - **Tab 2: Deep-Dive Stock Analysis**
    - Ô chọn/nhập mã cổ phiếu (VD: `FPT`, `HPG`, `VCB`, `SSI`) + chọn khung thời gian hiển thị (3M, 6M, 1Y, 2Y).
    - **Biểu đồ Plotly đa tầng (4 subplots đồng bộ trục X):**
      1. Biểu đồ Nến (Candlestick) + `SMA20`, `SMA50`, `SMA200` + dải `Bollinger Bands` + đánh dấu điểm Entry / SL / TP.
      2. Biểu đồ Khối lượng (`Volume` xanh/đỏ theo nến) + đường `Vol MA20`.
      3. Chỉ báo `RSI(14)` với vùng tham chiếu `30 - 70` và vùng tích cực `45 - 65`.
      4. Chỉ báo `MACD(12, 26, 9)` gồm MACD line, Signal line và Histogram.
    - **Bảng chỉ số tài chính** (P/E, P/B, ROE, ROA, EPS, Tăng trưởng 4 quý).
    - **Nhận định chi tiết bằng Tiếng Việt (Rule-based Natural Language Generator):** Tự động tổng hợp xu hướng, trạng thái động lượng, dòng tiền, nền tảng cơ bản và khuyến nghị hành động cụ thể.
  - **Tab 3: Backtest Results**
    - Tùy chọn backtest trên 1 mã cụ thể hoặc danh mục rổ VN30 (vốn ban đầu mặc định 100,000,000 VND).
    - Hiển thị 4 KPI cards: `Total Return`, `VN-Index Return`, `Win Rate`, `Max Drawdown`.
    - Biểu đồ Plotly **Equity Curve** (Đường cong vốn chiến lược vs VN-Index) & biểu đồ **Underwater Drawdown**.
    - Bảng chi tiết lịch sử các lệnh đã khớp (Ngày mua, Giá mua, Ngày bán, Giá bán, Lý do thoát lệnh, % Lãi/Lỗ).

- **(Tùy chọn mở rộng) `api.py` (FastAPI):**
  - `GET /health`
  - `GET /api/v1/top-picks?universe=vn30&min_score=65`
  - `GET /api/v1/stocks/{symbol}`
  - `POST /api/v1/backtest/{symbol}`

---

### Phase 7: Kiểm thử & Nghiệm thu (Verification Plan)
1. **Unit Tests (`pytest tests/`):**
   - Tạo dữ liệu OHLCV giả lập (mock DataFrame) để kiểm tra độ chính xác của `SMA`, `EMA`, `RSI`, `MACD`, `Bollinger Bands`, `ATR`.
   - Kiểm tra biên logic chấm điểm (đảm bảo điểm luôn nằm trong `[0, 100]`, `Take-Profit` luôn thỏa `R:R >= 1:2`).
   - Kiểm tra backtester không bị look-ahead bias và tuân thủ T+2.5.
2. **Integration Test:**
   - Chạy `data_loader` với tập mẫu 5 mã VN30 (`FPT`, `VCB`, `HPG`, `SSI`, `MWG`) + `VNINDEX`, xác nhận dữ liệu lưu vào `data/market_data.db` và lần chạy thứ 2 chỉ thực hiện incremental update.
3. **UI Smoke Test:**
   - Khởi chạy `streamlit run app.py`, kiểm tra cả 3 tabs render đầy đủ biểu đồ Plotly, không lỗi `NaN` hay exception khi đổi mã cổ phiếu.

---

## 4. Lưu ý Nghiệp vụ Đặc thù Chứng khoán Việt Nam
- **Độ dài dữ liệu khởi tạo:** Bắt buộc tải tối thiểu 2 năm dữ liệu lịch sử để tính `SMA200` đầy đủ trước khi chạy Backtest 1 năm.
- **Giá điều chỉnh:** Luôn sử dụng giá đã điều chỉnh cổ tức/chia tách từ `vnstock3` để tránh tín hiệu giả (false breakdown) vào ngày giao dịch không hưởng quyền.
- **Đặc thù ngành Ngân hàng/Tài chính:** Một số chỉ số BCTC của ngân hàng (như doanh thu thuần/tổng thu nhập hoạt động) có cấu trúc khác doanh nghiệp sản xuất; cần xử lý fallback an toàn khi cột dữ liệu bị thiếu hoặc `None`.
- **Rate-limit API:** Nguồn dữ liệu miễn phí có giới hạn tần suất gọi; cơ chế caching SQLite/PostgreSQL + incremental update là bắt buộc để Dashboard phản hồi tức thì.

---

## 5. Chiến lược Deploy Miễn phí (Git -> Cloud, Không cần chạy trên máy cá nhân)

### 5.1. Kiến trúc Stack Free Khuyến nghị (0 VND/tháng, không cần thẻ tín dụng)

| Thành phần | Nền tảng đề xuất | Giới hạn Free Tier | Lý do chọn |
| :--- | :--- | :--- | :--- |
| **Source & CI/CD** | **GitHub** + **GitHub Actions** | 2,000 phút/tháng (private) / Không giới hạn (public) | Tự động chạy `pytest` khi push & chạy cronjob cập nhật dữ liệu mỗi ngày sau 15:30 ICT. |
| **Database (Persistent)** | **Neon.tech** hoặc **Supabase** (PostgreSQL) | 500 MB storage (Neon/Supabase) | Dữ liệu ~1,600 mã x 500 phiên chỉ tốn ~80–120 MB; **không bị mất** khi web app sleep/redeploy. |
| **Dashboard Hosting** | **Streamlit Community Cloud** | Unlimited public apps (1GB RAM) | Kết nối trực tiếp repo GitHub, tự redeploy khi `git push`, hỗ trợ `Secrets` cho `DATABASE_URL`. |
| **API Hosting (Nếu dùng `api.py`)** | **Render Free** hoặc **Hugging Face Spaces** | Render sleep sau 15 phút idle; HF Spaces 16GB RAM (Docker) | Chỉ cần nếu muốn tách riêng FastAPI; nếu dùng Streamlit đơn thuần thì không cần deploy thêm service này. |

### 5.2. Quy trình Triển khai & Vận hành

1. **Bước 1 — Chuẩn bị Code & Cấu hình Cloud trong Repo:**
   - `config.py` đọc `DATABASE_URL` theo thứ tự ưu tiên: `os.getenv("DATABASE_URL")` -> `st.secrets["DATABASE_URL"]` -> fallback `sqlite:///data/market_data.db`.
   - `runtime.txt` khóa phiên bản Python `python-3.11` để tương thích tốt với `vnstock3` và `pandas-ta` trên môi trường Linux cloud.
   - `.github/workflows/daily_update.yml` cấu hình cron `45 8 * * 1-5` (tức **15:45 giờ Việt Nam**, Thứ 2–Thứ 6 sau khi đóng cửa HOSE/HNX) để tự động chạy `python -m src.data_loader --universe vn30` (hoặc toàn thị trường).
2. **Bước 2 — Tạo Cloud Database Free (Neon hoặc Supabase):**
   - Tạo 1 project PostgreSQL miễn phí -> copy chuỗi kết nối `postgresql://user:pass@host/dbname?sslmode=require`.
3. **Bước 3 — Push lên GitHub & Cấu hình Secrets:**
   - Push toàn bộ mã nguồn trong `ck-project` lên GitHub repository.
   - Vào **GitHub Repo -> Settings -> Secrets and variables -> Actions**: thêm secret `DATABASE_URL`.
   - Chạy thử workflow `daily_update.yml` bằng tay (`workflow_dispatch`) ngay trên web GitHub để nạp dữ liệu lần đầu vào Cloud DB.
4. **Bước 4 — Deploy lên Streamlit Community Cloud:**
   - Truy cập `share.streamlit.io` -> chọn repo GitHub -> chọn Main file path: `app.py`.
   - Vào **App Settings -> Secrets**: dán `DATABASE_URL = "postgresql://..."`.
   - Bấm **Deploy** -> nhận URL public để truy cập mọi lúc từ trình duyệt mà không cần bật máy cá nhân.


