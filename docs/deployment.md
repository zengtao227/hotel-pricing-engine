# 部署说明

## 当前运行环境

- **服务器**：一台 VPS（Oracle Cloud ARM A1；IP 见你自己的服务器记录，本文用 `<服务器 IP>` 代替）
- **项目路径**：`/data/projects/hotel-pricing-engine`
- **访问地址**：`https://hotel.zengsg.dpdns.org`
- **运行方式**：systemd 服务 `hotel-pricing-engine.service`
- **认证**：默认需要 `HOTEL_APP_PASSWORD`；只有显式设置 `HOTEL_ALLOW_UNAUTHENTICATED=1` 才不要密码，用于纯 Demo 或本地调试（本地调试时加 `--server.address 127.0.0.1`，只让本机连进来）

## systemd 服务

服务文件：`/etc/systemd/system/hotel-pricing-engine.service`

当前启动命令：

```bash
/data/projects/hotel-pricing-engine/.venv/bin/python3 -m streamlit run app/streamlit_app.py \
  --server.port 8501 \
  --server.address 127.0.0.1 \
  --server.headless true
```

### Python 环境与依赖

- 解释器：uv 安装的 CPython 3.12，位于 `/data/projects/hotel-python-runtime/`（不用系统自带的 Python 3.9：它装不上锁文件里的 pandas 3 / Streamlit 1.58）。
- 虚拟环境：`/data/projects/hotel-pricing-engine/.venv`（`uv venv --relocatable --python 3.12` 创建）。
- **依赖一律按 `requirements.lock` 安装**，保证线上和本地测试是同一套版本：

```bash
cd /data/projects/hotel-pricing-engine
UV_PYTHON_INSTALL_DIR=/data/projects/hotel-python-runtime \
  uv pip sync --python .venv/bin/python --only-binary :all: requirements.lock
sudo systemctl restart hotel-pricing-engine
```

- SELinux（Enforcing）：解释器目录需标为 `bin_t`，否则 systemd 启动报 203/EXEC：
  `sudo semanage fcontext -a -t bin_t "/data/projects/hotel-python-runtime(/.*)?" && sudo restorecon -Rv /data/projects/hotel-python-runtime`
- 2026-11-19 从 Python 3.9 切换时的旧环境备份：`/data/projects/hotel-venv-py39-backup`。回滚：停服务 → 把当前 `.venv` 移走 → 把备份移回 `.venv` → 启动服务。

常用操作：

```bash
sudo systemctl status hotel-pricing-engine --no-pager
sudo systemctl restart hotel-pricing-engine
sudo journalctl -u hotel-pricing-engine -n 80 --no-pager
```

开机自启：

```bash
sudo systemctl enable hotel-pricing-engine
```

服务设置了 `Restart=always`，进程异常退出后会自动拉起。Streamlit 只监听 `127.0.0.1:8501`，不直接暴露公网。

## 域名与 DNS 配置

### 域名信息

| 项目 | 内容 |
|------|------|
| 主域名 | `zengsg.dpdns.org` |
| 注册商 | DigitalPlat FreeDomain |
| 有效期 | 2027 年 6 月 8 日 |
| DNS 托管 | Cloudflare |
| NS 记录 | andronicus.ns.cloudflare.com / gail.ns.cloudflare.com |

### 已规划子域名

在 Cloudflare DNS 面板添加 A 记录，指向 `<服务器 IP>`：

| 子域名 | 用途 | 状态 |
|--------|------|------|
| `hotel.zengsg.dpdns.org` | 酒店定价 MVP | 已启用 |

> 其他项目子域名（如 `panel.zengsg.dpdns.org`、`audit.zengsg.dpdns.org`）可按需在 Cloudflare 添加，不需要重新注册域名。

### 在 Cloudflare 添加 A 记录步骤

1. 登录 Cloudflare → 选择 `zengsg.dpdns.org`
2. DNS → Records → Add record
3. Type: A，Name: `hotel`，IPv4: `<服务器 IP>`，Proxy: 建议开启（橙色云朵）
4. 保存

## Caddy 配置

配置文件：`/etc/caddy/Caddyfile`

当前 hotel 条目：

```
hotel.zengsg.dpdns.org {
    reverse_proxy localhost:8501
}
```

更新 Caddyfile 域名后执行：
```bash
sudo systemctl reload caddy
```

### 启用访问保护（公网必需）

**方案一：应用层密码门（必需，推荐）**

在 systemd 服务的 `[Service]` 段添加环境变量，Streamlit 启动时读取：

```ini
[Service]
Environment="HOTEL_APP_PASSWORD=你的密码"
ExecStart=/path/to/.venv/bin/python -m streamlit run app/streamlit_app.py \
  --server.port 8501 --server.address 127.0.0.1 --server.headless true
```

修改后：
```bash
sudo systemctl daemon-reload
sudo systemctl restart hotel-pricing-engine
```

未设置 `HOTEL_APP_PASSWORD` 时，应用会默认拒绝访问。若确实要开放纯 Demo 站，必须显式设置 `HOTEL_ALLOW_UNAUTHENTICATED=1`，且不得上传真实客户数据。本地无密码调试用同一个开关，启动时加 `--server.address 127.0.0.1`，只让本机连进来。

> 注意：应用没有“本机免登录”。部署在代理后面时，Streamlit 的 `st.context.ip_address` 取自 `X-Forwarded-For`，可能被伪造；真正的本机访问反而返回空值，所以不能用它决定是否放行。旧开关 `HOTEL_ALLOW_LOCAL_UNAUTHENTICATED` 已移除，设了也不起作用。

**方案二：Caddy basic_auth（网络层加固）**

先生成 bcrypt 哈希（在服务器上执行）：
```bash
caddy hash-password --plaintext '你的密码'
# 输出类似：$2a$14$...（复制备用）
```

修改 `/etc/caddy/Caddyfile`（注意 `header_up` 必须写在 `reverse_proxy` 块内部）：
```
hotel.zengsg.dpdns.org {
    basic_auth {
        # 用户名 admin，哈希值替换为上面生成的结果
        admin $2a$14$xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
    }
    reverse_proxy localhost:8501 {
        # 转发真实登录用户名给应用，用于审计日志 actor 字段。
        # 先清除客户端伪造的同名头，再注入 Caddy 认证用户名。
        header_up -X-Remote-User
        header_up X-Remote-User {http.auth.user.id}
    }
}
```

重载配置：
```bash
sudo systemctl reload caddy
```

> 两种方案可叠加使用（网络层 + 应用层双重保护），也可单独使用任意一种。密码哈希或明文密码均不得写入 Git。

> **安全要点（公开演示模式必读）**：应用默认不信任 `X-Remote-User` 头。
> 只有在 systemd `[Service]` 段显式添加 `Environment="HOTEL_TRUST_REMOTE_USER=1"` 时，
> 应用才会读取该头作为审计日志操作人。
>
> 启用 `HOTEL_TRUST_REMOTE_USER=1` 时，**必须**同时在 Caddy `reverse_proxy` 块内
> 先清除客户端自带的同名头，否则任何访客都可以伪造操作人身份：
> ```
> reverse_proxy localhost:8501 {
>     header_up -X-Remote-User          # 先清除客户端伪造的头
>     header_up X-Remote-User {http.auth.user.id}   # 再注入 Caddy 认证的真实用户名
> }
> ```
> 未启用 `HOTEL_TRUST_REMOTE_USER=1` 时，actor 字段始终显示为手动输入框（demo 模式），
> 无论 `X-Remote-User` 头是否存在都不影响应用行为。
>
> 真实试点需要严格审计操作人时，再额外设置 `Environment="HOTEL_STRICT_ACTOR=1"`。
> 该模式要求同时启用 `HOTEL_TRUST_REMOTE_USER=1` 且代理实际注入可信 `X-Remote-User`；
> 否则应用会停止审批页渲染，避免回退为手动 actor。

> **反向代理下的登录限速**：如果希望登录失败限速按真实访客 IP 计数，
> 可在 systemd 中设置 `Environment="HOTEL_TRUST_PROXY_HEADERS=1"`。
> 仅当 Caddy 是唯一公网入口，并且 `reverse_proxy` 内清除并覆盖客户端传入的 IP 头时才启用：
> ```
> reverse_proxy localhost:8501 {
>     header_up -X-Forwarded-For
>     header_up X-Forwarded-For {remote_host}
>     header_up -X-Real-IP
>     header_up X-Real-IP {remote_host}
> }
> ```
> 启用后，应用只有在自身看到的连接来源是 loopback（例如 Caddy -> Streamlit 的 `127.0.0.1`）时，
> 才会用这些代理头作为登录限速 key；直接公网 IP 连接仍以 `st.context.ip_address` 为准。
>
> 不启用时也要注意：Streamlit 1.58 会把本机代理传来的 `X-Forwarded-For` 当作访客 IP，登录限速同样会用到它。
> 所以代理必须忽略或覆盖客户端自带的这个头，否则访客不断换地址就能躲过锁定。
> Caddy 没有配置 `trusted_proxies` 时默认就会忽略它；换用其他代理或端口转发前，先确认这一点。

---

## 数据对接要求

> 每次接入一家新酒店，对方最常问的第一个问题是"需要提供什么数据"。本节是标准答案，可以直接发给酒店 IT 或管理层。

### 概述

系统需要三张表。酒店 PMS（物业管理系统，即前台每天用的订单和房间管理软件）通常都能导出这三张报表，格式为 Excel 或 CSV。

> **PMS** 指酒店用于管理订单、库存和价格的核心系统，常见软件包括西软、中软云、飞象科技（国内），以及 Cloudbeds、Opera Cloud、Mews（国际）。

---

### 表 1：订单表（bookings）

每条记录 = 一笔预订（或一个入住房型×晚数组合）。

| 字段名 | 类型 | 是否必填 | 含义 | PMS 常见对应字段名 |
|--------|------|----------|------|------------------|
| `booking_id` | 文本 | 是 | 订单唯一编号 | 订单号、ReservationID、FolioNo |
| `hotel_id` | 文本 | 是 | 酒店标识（单店可固定填写酒店缩写） | HotelCode、PropertyID |
| `room_type` | 文本 | 是 | 房型名称，须与库存表和价格表保持一致 | RoomType、RoomCategory、房型 |
| `booking_date` | 日期 | 是 | 预订创建日期（客人下单那天） | BookingDate、ReservationDate、创建时间 |
| `check_in_date` | 日期 | 是 | 入住日期 | ArrivalDate、CheckIn、到店日期 |
| `check_out_date` | 日期 | 是 | 退房日期 | DepartureDate、CheckOut、离店日期 |
| `nights` | 整数 | 是 | 住宿晚数（= 退房日期 - 入住日期） | Nights、LOS |
| `rooms` | 整数 | 是 | 本次预订间数 | Rooms、Units、间数 |
| `daily_rate` | 数字 | 是 | 每晚实收房价（税前，单间单晚） | RoomRate、ADR、日均价 |
| `gross_room_revenue` | 数字 | 是 | 订单总客房收入（= daily_rate × rooms × nights） | GrossRevenue、TotalRevenue |
| `net_room_revenue` | 数字 | 是 | 扣除取消损失后净收入（取消订单填 0） | NetRevenue |
| `channel` | 文本 | 是 | 预订来源渠道 | BookingChannel、Source、来源 |
| `status` | 文本 | 是 | 订单状态：`confirmed`（已确认）、`stayed`（已入住）、`cancelled`（已取消） | Status |
| `cancelled_at` | 日期 | 否 | 取消时间（未取消留空） | CancellationDate、取消时间 |

**日期格式**：统一使用 `YYYY-MM-DD`，例如 `2026-03-15`。

**渠道字段建议值**：`Direct`（官网/前台直订）、`Booking.com`、`携程`、`美团`、`Expedia`、`Corporate`（协议客户）。名字可以自定义，保持与酒店自身叫法一致即可。

---

### 表 2：库存表（inventory）

每条记录 = 某房型在某天的可售间数。每天每房型一行。

| 字段名 | 类型 | 是否必填 | 含义 | PMS 常见对应字段名 |
|--------|------|----------|------|------------------|
| `hotel_id` | 文本 | 是 | 酒店标识（与订单表保持一致） | HotelCode |
| `room_type` | 文本 | 是 | 房型名称（与订单表保持一致） | RoomType |
| `stay_date` | 日期 | 是 | 日期（每天一行） | Date、StayDate |
| `available_rooms` | 整数 | 是 | 该日期该房型可售总间数（含已售和未售） | AvailableRooms、Availability、总间数 |
| `out_of_order_rooms` | 整数 | 否 | 维修停售间数（没有可填 0） | OutOfOrder、OOO |

**建议导出范围**：过去 90 天 + 未来 60 天，以支持历史分析和未来推荐。

---

### 表 3：当前价格表（current_prices）

每条记录 = 某房型在某天的当前挂牌基准价。每天每房型一行。

| 字段名 | 类型 | 是否必填 | 含义 | PMS / Channel Manager 常见对应字段名 |
|--------|------|----------|------|--------------------------------------|
| `hotel_id` | 文本 | 是 | 酒店标识（与订单表保持一致） | HotelCode |
| `room_type` | 文本 | 是 | 房型名称（与订单表保持一致） | RoomType |
| `stay_date` | 日期 | 是 | 日期（每天一行） | Date、StayDate |
| `current_price` | 数字 | 是 | 当前内部审批挂牌价（税前，不是 OTA 展示价） | RackRate、ListedPrice、BaseRate、挂牌价 |

> **说明**：`current_price` 是酒店内部审批和管理用的基础价格，不是 OTA 平台（携程/Booking）最终展示给客人的折扣价。OTA 展示价由系统根据渠道折扣规则自动计算，不需要酒店额外提供。

**建议导出范围**：未来 60 天（今天到今天后 60 天）。

---

### 导出格式要求

| 项目 | 要求 |
|------|------|
| 文件格式 | CSV（UTF-8 编码）或 Excel（.xlsx） |
| 日期格式 | `YYYY-MM-DD`（如 `2026-03-15`） |
| 数字格式 | 纯数字，不含货币符号，不含千位分隔符（即 `388` 而非 `¥388` 或 `388.00元`） |
| 空值 | 非必填字段无值时留空，不填 `N/A`、`-`、`null` |
| 房型名称 | 三张表的房型名称必须完全一致（区分大小写） |
| 文件名规范 | `bookings_YYYYMMDD.csv`、`inventory_YYYYMMDD.csv`、`current_prices_YYYYMMDD.csv` |

---

### 常见 PMS 导出路径参考

| PMS | 导出路径（参考，以实际版本为准） |
|-----|-------------------------------|
| 西软 PMS | 报表中心 → 营业日报 → 自定义字段导出 CSV |
| 中软云 | 数据中心 → 订单报表 → 按日期范围导出 |
| 飞象科技 | 运营报表 → 入住数据 → 导出 Excel |
| Cloudbeds | Reports → Reservations → Export CSV |
| Opera Cloud | Reports → Reservation Activity → Export |
| Mews | Reporting → Reservations → CSV export |
| 无 PMS（Excel 管理） | 直接按三张表的字段整理成 CSV 发送即可 |

> 如果酒店 PMS 导出的字段名与上述不同，只需提供一份样例文件，我们会制作一份字段映射配置，后续导入全自动处理。

---

### 数据更新频率

| 阶段 | 更新方式 | 更新频率 |
|------|----------|---------|
| 试用阶段（手动） | 酒店 IT 手动导出并发送 CSV | 每周或每天一次 |
| 正式运行（自动） | PMS 定时导出 → SFTP 推送到服务器 | 每天凌晨 2:00 自动运行 |
| 规模化阶段 | PMS API 直连 | 实时或每 15 分钟一次 |

自动同步配置方法见 `docs/roadmap.md` Phase 5A 节。

---

## 注意事项

### 1. 向中国大陆酒店演示时的限制

**访问速度**：VPS 在法兰克福，中国大陆到欧洲的延迟约 200–300ms，页面加载会明显偏慢。正式商业演示建议迁移到：
- 另一台地理位置离用户更近的 VPS（延迟更低）
- 国内云服务器（阿里云/腾讯云）

**数据合规**：酒店历史订单数据属于商业敏感数据。将真实数据上传到境外服务器，在国内合规层面存在顾虑（尤其规模较大的酒店）。建议：
- 演示阶段统一使用系统内置的 Demo 数据，不上传真实数据
- 正式落地时，优先部署在国内服务器，或帮客户本地部署

### 2. 服务器安全规范

- Streamlit 只监听 `127.0.0.1:8501`，不直接对外暴露
- 对外访问统一通过 Caddy（80/443 端口）
- 设置 `HOTEL_APP_PASSWORD` 可启用应用层密码门；也可在 Caddy 层加 `basic_auth`，见上方配置说明
- 应用由 systemd 托管，VPS 重启后会自动恢复
- 不要将 `.env` 或包含真实客户数据的文件提交到 GitHub

### 3. 竞品参考

- **Atomize**：AI 酒店收益管理，含 Autopilot 自动定价、竞品数据、多物业支持
- **PriceLabs**：动态定价，支持 Booking/Airbnb/VRBO 同步，覆盖 150+ 国家 600,000+ 物业
- **Lighthouse**：酒店定价技术独角兽

本项目定位：**轻量级智能调价助手**，面向中小酒店、精品酒店、民宿，以及酒店管理教学场景。不与上述产品正面竞争，核心差异在于：决策支持而非全自动调价，推荐结果可解释，部署简单。

---

## 当前运营策略：受控演示模式

**默认不要让公网入口无密码运行。**

原因：
- 应用包含 CSV 上传、数据预览、审批模拟和审计日志下载能力
- 演示站也可能被误上传真实酒店数据
- 无密码公网入口会被爬虫、扫描器和无关访问者反复触发

推荐做法：
- 对销售演示使用 `HOTEL_APP_PASSWORD`
- 需要完全公开的纯 Demo 站时，显式设置 `HOTEL_ALLOW_UNAUTHENTICATED=1`
- 需要本地无密码开发时，同样设置 `HOTEL_ALLOW_UNAUTHENTICATED=1`，并用 `--server.address 127.0.0.1` 启动
- 公开 Demo 站只使用内置数据，不上传真实酒店 CSV

---

## 第一个客户上线清单

**签约后，按以下顺序操作，预计半天完成。**

### 第一步：获取数据

- [ ] 向客户索取三张表（bookings、inventory、current_prices），格式参考 `docs/data-requirements.md`
- [ ] 如果客户 PMS 导出字段名不同，让他们发一份样本，制作字段映射配置，后续导入自动处理
- [ ] 用系统内置的「上传 CSV」功能验证数据格式，检查校验报错并反馈给客户修正

### 第二步：部署客户专属实例

为客户开一个独立部署，**不要复用当前的公开演示站**。
独立部署的好处：公开演示站继续开放给其他潜在客户看，客户的真实数据完全隔离。

在 VPS 上新建一个服务实例（以 `grand` 酒店为例）：

```bash
# 1. 在同一台 VPS 上再克隆一份独立代码目录（不要 symlink：审计库在 <代码目录>/data/audit_logs），端口改成 8502
#    在新目录按上文「Python 环境与依赖」建 .venv 并按 requirements.lock 安装
sudo cp /etc/systemd/system/hotel-pricing-engine.service \
        /etc/systemd/system/hotel-grand.service

# 2. 编辑新服务，修改端口和密码
sudo nano /etc/systemd/system/hotel-grand.service
```

`hotel-grand.service` 关键差异：
```ini
[Service]
# 必须是独立目录，不能与演示站共用
WorkingDirectory=/data/projects/hotel-grand
Environment=HOTEL_APP_PASSWORD=客户设定的密码
ExecStart=/data/projects/hotel-grand/.venv/bin/python -m streamlit run app/streamlit_app.py \
  --server.port 8502 --server.address 127.0.0.1 --server.headless true
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now hotel-grand
```

### 第三步：配置 Caddy 子域名

在 Cloudflare 为客户添加一条 A 记录（例如 `grand.zengsg.dpdns.org → <服务器 IP>`），  
然后在 Caddyfile 添加：

```
grand.zengsg.dpdns.org {
    basic_auth {
        # 用 caddy hash-password 生成哈希，不要把明文密码写进这里
        admin $2a$14$xxxxxxxxxxxxxxxxxxxxxxxx
    }
    reverse_proxy localhost:8502 {
        header_up -X-Remote-User
        header_up X-Remote-User {http.auth.user.id}
    }
}
```

> 推荐 Caddy `basic_auth` + 应用层密码双重保护，前者挡爬虫，后者在 Streamlit 会话层标记身份。

```bash
sudo systemctl reload caddy
```

### 第四步：验收检查

- [ ] 用浏览器访问客户专属地址，确认密码门正常弹出
- [ ] 上传客户真实数据，确认校验通过，各 Tab 数据正确
- [ ] 公开演示站 `hotel.zengsg.dpdns.org` 仍然可以无密码访问（用 Demo 数据）

### 第五步：告知客户

把以下信息发给客户：
- 访问地址（客户专属子域名）
- 登录密码
- 数据更新方式（手动上传 CSV，或稍后配置 SFTP 自动同步）

---

## 多客户扩展规划

每新增一个客户，重复「第二步 + 第三步」即可：
- 新服务：`hotel-xxx.service`，端口递增（8502、8503…）
- 新子域名：`xxx.zengsg.dpdns.org`
- 新密码：每个客户独立

当客户数量超过 5 个，或客户要求本地部署、国内服务器时，参考 `docs/roadmap.md` Phase 5A/5B 的方案升级为数据库隔离的多租户架构。
