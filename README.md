# OmniQuant v17-S1 自動更新實戰儀表板

這是一套**完全獨立運作、免灌任何軟體、免費託管在雲端**的網頁版量化儀表板。
設定完成後，GitHub 雲端伺服器會在**每個交易日盤中 09:05–12:35 每 30 分鐘、尾盤 13:05/13:15/13:25 每 10 分鐘、以及盤後 14:00/15:00（共 13 次）**自動抓取最新台股大盤、美債與 ETF 報價（包含 `0050`、`006208`、`009816`、`00865B`、`00695B`），重新計算當日指令並更新網頁，完全不需要人工或 AI 餵資料。

## 3 步驟免灌軟體上線教學（全程瀏覽器操作）

### 步驟 1：建立免費 GitHub 空間
1. 用瀏覽器打開 [github.com](https://github.com) 註冊或登入免費帳號。
2. 點右上角 **`+`** → **`New repository`**。
3. Repository name 輸入一個好記的英文名稱（例如 `omniquant-s1`），權限選 **`Public`**（免費版 GitHub Pages 需設為公開），點 **`Create repository`**。

### 步驟 2：拖拉上傳檔案
1. 把這個壓縮檔解壓縮。
2. 在剛建好的 GitHub 專案頁面上，點 **`uploading an existing file`**。
3. 把解壓縮資料夾裡面的**所有檔案與資料夾**（含 `index.html`、`update_site.py`、`dashboard_template.html`、`requirements.txt`、`data` 資料夾、以及 `.github` 資料夾）一起拖進去上傳，按最下方的 **`Commit changes`**。
   > 小提醒：若你的電腦預設隱藏 `.github` 開頭的資料夾，請先在檔案總管開啟「顯示隱藏的項目」（Mac 按 `Cmd + Shift + .`），確認 `.github/workflows/daily_update.yml` 也有一起上傳，雲端才會自動排程更新。

### 步驟 3：開啟免費網頁網址（GitHub Pages）
1. 點專案頁面上方的 **`Settings`** → 左側選單點 **`Pages`**。
2. 在 **Build and deployment → Branch** 選擇 **`main`** 與 **`/ (root)`**，按 **`Save`**。
3. 等約 1 分鐘後重新整理頁面，畫面上就會出現你的專屬網址：
   `https://<你的GitHub帳號>.github.io/omniquant-s1/`
4. 把這個網址存成手機書籤或分享給朋友即可！

## 如何隨時手動立即更新？
除了週一至週五盤中與盤後共 13 次自動更新之外，你也可以隨時點專案上方的 **`Actions`** → 左側點 **`OmniQuant v17-S1 盤中與盤後高頻自動更新`** → 點右側 **`Run workflow`**，約 30 秒後網頁就會更新到最新即時報價。
