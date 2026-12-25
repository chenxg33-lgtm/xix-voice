# 桌面副屏的数据

```
Iris（只读接口） ← xix-desk-feed（账户 xixdesk，持只读令牌） → /var/lib/xix-desk/desk.json
                                                              ↓ 只读
                              xix-voice：GET /xiaozhi/desk（副屏）、每轮对话的提示词（语音）
```

- 语音服务不持有 Iris 令牌，出网规则不用改。
- 只取 `permission` 和隐私档都是 open / standard 的卡；没挂卡的任务、测试数据、其他档位一律不写进快照。
- 快照里的任务标题会随对话发给语音服务所用的大模型。
- 快照超过 `iris_desk.max_age_seconds`（默认 5 分钟）视为不可用：接口回 503，语音直说连不上。

- 设备页（Iris `/devices`）上的名称、性格、音量也经快照下发；音量只在 `volume_rev` 变了时套用一次。
  快照程序顺带把设备最近联系时间和音量转报给 Iris，页面据此显示在不在线。
- 勿扰开关同理：快照里的 `quiet` 只在 `quiet_rev` 变了时套用一次，设备用 `X-Quiet` 报回实际状态。

语音这边和副屏有关的行为：

- 叫醒后设备立刻录音，连上再补发。识别组件没就绪时收到的声音先排队（`core/connection.py`），不会丢第一句话。
- 不是对它说的话，模型调用 `stay_silent`（`plugins_func/functions/stay_silent.py`）：不出声，直接断开。靠模型判断，偶尔会判错。
- 「没事了」「不用了」「再见」和「息屏」「关屏幕」不经过大模型：回一声「好的」就断开（`core/handle/quickEndHandle.py`，只认整句）。
  息屏调用设备的 `self.screen.turn_off`；设备没有这个工具时交给大模型回答。
- 读音不对的名字写在服务器私有配置 `iris_desk.readings`，不要写进这个公开仓库。

测试：在 `main/xiaozhi-server` 下跑 `python -m pytest -q tests/desk`。

安装：建系统账户 `xixdesk`；`xix_desk_feed.py` 放 `/usr/local/lib/xix-desk/`；
`/etc/xix-desk/env` 写 `XIX_DESK_BASE_URL`、`XIX_DESK_OWNER`（用户的 actor id）、可选的 `XIX_DESK_EXCLUDE`、`XIX_DESK_SEEN_FILE`（和语音服务配置的 `iris_desk.seen_file` 是同一个文件）；
`/etc/xix-desk/token` 放只有 `read` 权限的令牌（root:root 0600）；启用 `xix-desk-feed.service`，再更新并重启 xix-voice。
