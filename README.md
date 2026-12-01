# Vietnam Stock Advisory & Quantitative Analysis System

Hệ thống phân tích định lượng, chấm điểm cổ phiếu (Cơ bản 40% + Kỹ thuật 60%), quản trị rủi ro (Entry / Stop-Loss / Take-Profit với R:R >= 1:2), kiểm thử chiến lược (Backtest vs VN-Index) và Dashboard tương tác cho thị trường chứng khoán Việt Nam (HOSE, HNX, UPCOM).

## Kiến trúc Triển khai Miễn phí (Cloud-Ready)

- **Dashboard:** Streamlit Community Cloud (`app.py`) + Plotly
- **Database Persistent:** Neon.tech hoặc Supabase PostgreSQL Free Tier (hỗ trợ fallback SQLite)
- **Tự động cập nhật dữ liệu:** GitHub Actions (`.github/workflows/daily_update.yml`) chạy 15:45 ICT (Thứ 2–Thứ 6) dùng `vnstock3`
- **CI Testing:** GitHub Actions (`.github/workflows/ci.yml`) chạy `pytest` tự động khi `git push`

## Các Module chính

- `src/database.py`: SQLAlchemy engine hỗ trợ PostgreSQL & SQLite (`stocks`, `daily_prices`, `fundamentals`, `recommendations_cache`).
- `src/data_loader.py`: Tải dữ liệu từ `vnstock3` (`VCI` / `TCBS` fallback), incremental update theo `MAX(date)`, retry backoff.
- `src/analyzer.py`: Tính `SMA(20,50,200)`, `EMA(12,26)`, `RSI(14)`, `MACD(12,26,9)`, `Bollinger Bands(20,2)`, `ATR(14)`, `Vol MA20` & đánh giá cơ bản (`ROE`, `P/E`, tăng trưởng 4 quý).
- `src/recommender.py`: Chấm điểm `0-100`, sinh tín hiệu `STRONG BUY` / `BUY` / `HOLD` / `SELL` / `WARNING`, tính `Entry`, `Stop-Loss`, `Take-Profit`, và tạo nhận định tiếng Việt.
- `src/backtester.py`: Backtest 1 năm theo giá Open `t+1`, tuân thủ quy tắc T+2.5, phí/thuế VN (0.15% mua, 0.25% bán), so sánh với `VNINDEX`.
- `app.py`: Dashboard Streamlit 3 tabs (*Market Overview & Top Picks*, *Deep-Dive Stock Analysis*, *Backtest Results*).
- `api.py`: FastAPI REST endpoints tùy chọn (`/health`, `/api/v1/top-picks`, `/api/v1/stocks/{symbol}`, `/api/v1/backtest/{symbol}`).

## Hướng dẫn Deploy Free (3 Bước)

1. **Tạo PostgreSQL miễn phí trên [Neon.tech](https://neon.tech) hoặc [Supabase](https://supabase.com):**
   - Copy connection string dạng `postgresql://user:pass@host/dbname?sslmode=require`.
2. **Cấu hình GitHub Secrets:**
   - Vào **Repo -> Settings -> Secrets and variables -> Actions -> New repository secret**.
   - Tạo secret `DATABASE_URL` với giá trị connection string ở trên.
   - Vào tab **Actions -> Daily Market Data Update -> Run workflow** để nạp dữ liệu VN30 lần đầu.
3. **Deploy lên [Streamlit Community Cloud](https://share.streamlit.io):**
   - Chọn repo này, Main file path: `app.py`.
   - Vào **App Settings -> Secrets**, dán:
     ```toml
     DATABASE_URL = "postgresql://user:pass@host/dbname?sslmode=require"
     ```
   - Bấm **Deploy**.
