# 汇丰美股网格交易模块

本模块从 Gmail 只读同步汇丰香港美股「全部執行」成交通知，按 FIFO 计算持仓与盈亏，并结合可编辑网格参数给出简体中文操作建议。工作日 21:00（Asia/Shanghai）自动同步；若开启每日推送，会复用系统已有 Bark / 附加推送通道发送晚间简报。

## Google Cloud OAuth 设置

1. 打开 [Google Cloud Console](https://console.cloud.google.com/)，创建或选择一个项目。
2. 启用 **Gmail API**。
3. 配置 OAuth 同意屏幕：用户类型选外部或内部均可；范围至少包含：
   - `openid`
   - `email`
   - `https://www.googleapis.com/auth/gmail.readonly`
4. 创建 **OAuth 客户端 ID**，应用类型选「Web 应用」。
5. 授权重定向 URI 必须与运行环境完全一致，例如：
   - 本机：`http://127.0.0.1:8000/api/hsbc/gmail/oauth/callback`
   - 公网：`https://your-domain/api/hsbc/gmail/oauth/callback`
6. 把客户端 ID 与密钥写入环境变量，不要写进代码或提交到 Git。

## 环境变量

| 变量 | 说明 |
|---|---|
| `GOOGLE_CLIENT_ID` | Google OAuth 客户端 ID |
| `GOOGLE_CLIENT_SECRET` | Google OAuth 客户端密钥 |
| `GOOGLE_REDIRECT_URI` | 与 Google 控制台登记的回调地址完全一致 |

Docker Compose 会把上述变量传入 `lifehub` 容器。也可在项目根目录放置 `.env`（已被 `.gitignore` 忽略）。

授权请求使用 `access_type=offline&prompt=consent`，以便保存 Refresh Token。Token 只存在本机 SQLite，不会通过 `/api/settings` 返回。

## 使用步骤

1. 登录 LifeHub，打开「汇丰美股网格」。
2. 点击「连接 Gmail」，完成 Google 授权。
3. 点击「立即同步」拉取历史与最新「全部執行」邮件。`未能執行` / `取消` 不会入账。
4. 按需修改各标的网格间距、每档股数，以及运行 / 暂停。
5. 默认网格：`GOOG` $15、`SPYM` $5、`NVDA` $15、`IAUM` $1，每档 1 股。
6. 在系统设置中配置 Bark 后，可打开「工作日 21:00 同步后发送 Bark 晚间简报」，或手动「同步并推送」「发送测试推送」。

## 核算口径

- 只统计全部执行成交，按交易编号去重。
- FIFO：卖出冲减最早剩余买入批次。
- 盈亏未计佣金、税费与汇兑。
- 行情来自 Yahoo Finance 1 分钟线（含盘前盘后）。
