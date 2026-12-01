# 鸿蒙 App 配对与华为 Push Kit

Life 网站账号和鸿蒙 App 是分开的。App 只保存 Life 的站点地址和一对配对令牌，用 `Authorization: Bearer <app_api_token>` 调用 `/api/app/*`。

不要把配对令牌、服务账号 JSON 或私钥提交到 Git，也不要写进示例环境文件。设置页保存的是服务器本机 SQLite 里的配置。

## 1. AppGallery Connect

1. 登录 [AppGallery Connect](https://developer.huawei.com/consumer/cn/service/josp/agc/index.html)，进入已有项目（或新建项目）并添加 HarmonyOS 应用。
2. 在应用里开通 **Push Kit / 推送服务**。
3. 打开 **项目设置**，复制 **Project ID**。这就是 Life 设置里的 `huawei_project_id`。
4. 在应用信息里复制应用的 **Client ID**（`client_id`）。把它填进鸿蒙工程里标成占位符的 `client_id`（例如 `agconnect-services.json` 或工程配置）。本仓库没有、也不应写入真实的应用 Client ID。
5. 使用与正式包一致的签名证书完成 DevEco 签名，否则 `pushService.getToken()` 拿不到可用于该应用的 Push Token。

## 2. 服务账号密钥（Push Kit V3 的 JWT）

HarmonyOS 5 / NEXT 的 Push Kit V3 不再使用旧的 OAuth Client Secret 换 access token。服务端要拿服务账号私钥本地签一个 JWT。

1. 打开华为开发者联盟的 **API 控制台**，选中与 AGC 相同的项目。
2. 创建服务账号并下载密钥 JSON。文件里有：
   - `project_id`
   - `key_id`
   - `sub_account`
   - `private_key`（`-----BEGIN PRIVATE KEY-----`）
3. 确认 JSON 里的 `project_id` 与 AGC 项目 ID 一致。

## 3. Life 设置 → 鸿蒙 App

1. **生成 / 轮换**配对令牌，复制到 App 的配对页，同时填写 Life 根地址，例如 `https://life.36xt.com:88`。轮换后旧令牌立即失效。
2. 打开 **启用华为 Push Kit**。
3. 凭证二选一：
   - 把下载的服务账号 JSON 整段贴进 **Client Secret**。Project ID / Client ID / Key ID 可以留空，会从 JSON 读取。
   - 或分开填：Project ID = `project_id`，Client ID = `sub_account`，Key ID = `key_id`，Client Secret = 私钥 PEM。
4. **通知 category** 保持 `WORK`（工作事项提醒 / 待办）。这是服务与通讯类。
5. 服务器访问不了 `push-api.cloud.huawei.com` 时，再勾选通过全局代理连接。
6. 保存后点 **发送测试推送**。App 需先调用 `POST /api/app/device` 登记 Push Token，否则测试会提示没有已注册设备。

Bark、附加推送地址（MeoW 等）的开关和地址都不变。华为通道是额外的一条。

## 4. 自分类权益与每日上限

在 AGC 申请 **通知消息自分类**，并开通服务与通讯里的 **WORK**（工作事项提醒：待办、日程）。获批后，请求里的 `category=WORK` 按服务与通讯发送，不占用下面的资讯营销条数。系统仍可能对异常流量做总频控。

如果自分类未开通，或请求里的 category 与已开通的权益不一致，Push Kit 会把这条通知改判为资讯营销（`MARKETING`），接口本身仍然接受。Life 不会因为未获权益而停止发送。

未获批时的上限（中国大陆，不含港澳台）：

- 每个自然日、每台设备、每个应用的资讯营销通知：**2 条**
- 仅新闻阅读且具备《互联网新闻信息服务许可证》的新闻类应用：**5 条**
- 云端和本地资讯营销共用这一额度

测试按钮和 Bark 测试（在华为推送已开启时）使用 `pushOptions.testMessage=true`。测试消息按项目每个自然日最多 1000 条计算，不占用设备上的 2 条营销额度。华为要求单次测试请求最多 10 个 Push Token，设备更多时会拆成多次请求。正式提醒、到期、成交和版本通知不是测试消息。

## 5. App 需要配合的点击行为

推送体里的点击动作为：

- `clickAction.actionType`: `1`（打开应用内页）
- `clickAction.action`: `lifehub.reminders`
- `clickAction.uri`: `lifehub://reminders`
- `clickAction.data`: `{ "tab": "reminders" }`

请在入口 Ability 的 `skills` 里增加对应的 `actions` / `uris`。没有匹配到页面时，华为会打开应用首页。

## 6. 接口

所有路径都要带 `Authorization: Bearer <配对令牌>`。已登录网站的 Cookie 也可以调用，方便在设置页里点测试。

`POST /api/app/device`

```json
{ "push_token": "华为 Push Token", "device_name": "Mate 70" }
```

返回 `{ "ok": true, "device_id": "1" }`。同一 Push Token 再次登记会更新设备名。

`GET /api/app/inbox?limit=100` 返回最新在前的 `{ "items": [{ "id", "title", "body", "group", "created_at", "source", "reminder_id" }] }`。

`GET /api/app/gold` 原样带上 `GET /api/ctrader/market/status` 的字段（`market`）和 `GET /api/ctrader/deals` 的字段（`deals`）。`open_deals` 是其中状态为 `open` 或 `partial` 的成交分组。上游报错会返回错误，不会改成空账本。

`GET /api/app/stocks` 原样带上 `GET /api/ibkr/overview` 的字段，并增加：

- `state: "unconfigured"`：网关未启用、未连接，且没有历史账本
- `state: "sync_error"`：最近一次同步失败。已有持仓和 `sync_status.last_error` / `gateway_status.last_error` 仍会返回
- `state: "empty"`：已经配置，但还没有持仓、净值或成交
- `state: "ok"`：有账本且最近同步没有失败

`POST /api/app/test-push` 发送一条华为测试通知；Bark 只在「启用消息推送」打开时一并发送。
