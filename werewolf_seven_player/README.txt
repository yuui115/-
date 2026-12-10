狼人殺 Online
https://werewolf-online-ughr.onrender.com/
安裝：在本資料夾開啟終端機，執行 python -m pip install -r requirements.txt
啟動：python app.py
瀏覽器開啟 http://127.0.0.1:5000

部署環境設定：
- APP_ENV=production：關閉 debug 並停用開發用測試房間功能。
- SECRET_KEY：正式環境必須由部署平台的環境變數／秘密設定提供；未設定或空白會拒絕啟動。不要提交至版本庫。
- CORS_ALLOWED_ORIGINS：可選的逗號分隔 Socket.IO 來源清單，例如
  https://game.example,https://play.example。未設定時僅允許同源連線。
- PORT：部署平台提供的 HTTP port；本機開發預設為 5000。

生產伺服器使用 requirements.txt 中的 Gunicorn 與 gthread worker，啟動命令：
gunicorn --bind 0.0.0.0:$PORT --worker-class gthread --workers 1 --threads 100 app:app
部署平台需支援 WebSocket，並將健康檢查路徑設為 /healthz。此命令適用於
Linux 類部署環境；本機開發仍可用 python app.py。Flask debug 只會在
APP_ENV=development 時依 FLASK_DEBUG 開啟，production 不會開啟。

Render 部署步驟：
1. 將整個 werewolf_seven_player 資料夾及其檔案上傳至 GitHub，保留資料夾
   名稱與結構，確認檔案位於 werewolf_seven_player/render.yaml、
   werewolf_seven_player/app.py 及 werewolf_seven_player/requirements.txt。
2. 在 Render Dashboard 選擇 New > Blueprint，連結該 GitHub 儲存庫並選擇
   要部署的分支。在 Blueprint Path 欄位填入
   werewolf_seven_player/render.yaml（這是 Blueprint 檔案路徑，不是服務根目錄）。
3. 檢視 Render 顯示的 Blueprint 變更，確認建立 werewolf-online Web Service
   後選擇 Deploy Blueprint。兩個路徑用途不同且都要保留：Dashboard 的
   Blueprint Path 指向 YAML 檔案；render.yaml 內的 rootDir 指向服務程式目錄。
   rootDir 已寫在檔案中，不需在 Dashboard 另設；也不需另改 buildCommand
   或 startCommand。Render 會從服務 rootDir 執行建置和啟動命令。
4. 等待部署完成且 /healthz 健康檢查通過，再使用 Render 提供的 HTTPS 網址
   開啟網站並測試建立／加入房間。服務需要 WebSocket 支援，Socket.IO CORS
   預設只允許同源；只有前後端分離時才設定 CORS_ALLOWED_ORIGINS。

Blueprint 使用免費方案、單一 Gunicorn gthread worker（100 threads）及
/healthz 健康檢查；Render 會產生 SECRET_KEY，不需自行建立或提交密鑰。
更新 GitHub 上的程式時，保留上述目錄結構，將修改提交並推送到已連結分支；
Render 會依 Blueprint 的同步／自動部署設定套用變更。其他主機需自行設定
相同環境變數、WebSocket 支援、上方啟動命令與健康檢查，不需使用 Render。

Render 免費服務在閒置時可能休眠，首次開啟需要等待喚醒；房間狀態存於
單一執行個體的記憶體，休眠、重啟、重新部署或執行個體更換都會結束
所有進行中的遊戲。設定為單一 Gunicorn worker 是必要的，請勿增加 worker
或副本；若要長期穩定營運，需改用常駐方案並將房間狀態移至共享儲存。
目前沒有房間狀態持久化或多執行個體協調；健康檢查成功不代表房間資料
已保存。長期部署前需選擇是否接受重啟即結束遊戲，或採用共享 Socket.IO
訊息佇列（例如 Redis）及相容的共享房間狀態方案。玩家帳號、永久遊戲
紀錄等資料庫需求也尚未實作。上線前仍需決定部署主機、是否需要多副本、
共享狀態／資料保存需求，並在目標主機驗證 WebSocket、環境秘密、HTTPS
網域與休眠／重啟行為；本專案尚未部署至外部服務。

正式房間支援 6–18 名玩家。房主可選擇人數預設，並調整每一張身份牌；
狼人和平民可重複，其他特殊角色每局最多一張。提供的預設人數／陣營
數量為：6 人 2/2/2、7 人 2/2/3、8 人 3/3/2、9 人 3/3/3、
10 人 3/3/4、11 人 4/4/3、12 人 4/4/4、13 人 4/4/5、
14 人 5/5/4、15 人 5/5/5、16 人 5/5/6、17 人 6/6/5、
18 人 6/6/6（狼人／神職／平民）。可在開局前改用其他已支援角色。

角色包含狼人、狼王、隱狼、白狼王、狼美人、惡靈騎士、石像鬼、
血月使徒；預言家、女巫、獵人、守衛、白痴、訓熊師、禁言長老、
攝夢人、騎士、魔術師、獵魔人、烏鴉、守墓人、占卜師；平民、
老流氓、野孩子、盜賊、炸彈人及丘比特。夜間行動依角色順序推進，
主持人可檢視進度；私人查驗、角色行動與重連狀態只會傳給相應玩家。

啟用警長時，第一天進行候選登記與投票；警長投票權為一般票的 1.5 倍，
警長出局時由主持人選擇傳遞徽章或撕毀。白天投票也會計入警長加權票
及烏鴉詛咒票。狼人可在白天自爆；白狼王可連帶擊殺一名玩家，血月使徒
自爆會令當晚神職技能失效。騎士可在投票前決鬥；遊戲結束依狼人、
好人與第三方存活情況判定，炸彈人及混合情侶另有特殊勝利條件。

遊戲沿用提供的規則：女巫整局解藥與毒藥各一次、每晚最多用一瓶，
預設第一晚可自救；隱狼始終被預言家視為好人；老流氓中毒或被獵人
射擊後延至入夜出局；獵魔人從第二晚起行動。主持人可在遊戲設定中
調整角色陣容，但目前沒有可調整的房規開關。

本程式沒有語音或聊天室；禁言狀態會顯示在玩家列表，無法阻止外部語音
發言。角色死亡能力由玩家或主持人提交目標。房間資料暫存於記憶體，
伺服器重啟後消失。正式房間在瀏覽器保存隨機重連憑證，可恢復玩家或
主持人身分與目前階段；請勿分享憑證。測試房間仍維持七名虛擬玩家，
其視窗 token 與正式房間重連憑證完全分離。
大廳階段離開會移除玩家並釋出座位；遊戲進行中返回首頁則保留玩家席位，
可由首頁按「重連保留中的房間」返回原局。同一正式房間憑證不能用來
建立或加入其他正式／測試房間，以免一個身分同時佔用多個房間。
