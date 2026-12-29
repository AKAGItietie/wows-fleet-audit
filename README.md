# WoWS 舰队体检 · 未开舰船统计

一个纯前端的《战舰世界》（World of Warships，**亚服 / 欧服 / 美服**）小工具：查出你港口里的全部舰船，统计其中**从未开过（0 场）**的那些，并按等级 / 舰种 / 国家 / 类型给出分布图和完整清单。

- **零安装**：就一个 `index.html`，浏览器打开即用（推荐部署到 GitHub Pages）
- **多区服**：亚服 / 欧服 / 美服任选，同一个 `application_id` 三服通用（各区服分别授权）
- **无后端**：所有请求由你的浏览器直接发往 Wargaming 官方 API，不经过任何第三方服务器
- **隐私**：`application_id` 和 `access_token` 只存在你本机浏览器的 localStorage
- **可导出**：未开船 / 全部在港舰船 CSV 清单，打印 / 存为 PDF

> 非官方工具，与 Wargaming 无关联。只读查询，不修改账号数据。

## 在线使用

在线使用：**<https://akagitietie.github.io/wows-fleet-audit/>**

本地试用：在本目录运行 `python -m http.server 8000`，打开 `http://127.0.0.1:8000/`。
（**不要用 file:// 直接双击打开**——那样无法接收 Wargaming 的授权回跳。）

## 使用步骤

### 1. 申请 application_id（免费，约 1 分钟）

1. 打开 <https://developers.wargaming.net/applications/>，用 Wargaming 账号登录
2. 点 **Add application** → 类型选 **Standalone / Mobile**（独立应用，不需要 IP 白名单）→ 填个名字 → 确定
3. 复制列表里的 `application_id`（32 位十六进制），填到页面第一步并保存

> `application_id` 是应用的身份标识，按 Wargaming 的要求不要公开分享，所以本项目不内置任何 ID。

### 2. 选择区服并授权 Wargaming 账号

先在「区服」下拉框选好你要查的服务器（亚服 Asia / 欧服 EU / 美服 NA），再点「登录并授权」→ 跳转到对应区服的 Wargaming 官方登录页（`api.worldoftanks.asia` / `.eu` / `.com`）→ 登录并点 Confirm → 自动跳回本页并保存访问令牌（约 14 天有效）。换区服时不用重新填 application_id，但要分别授权（令牌按区服分开保存）。

### 3. 开始统计

点「开始统计」：读取在港舰船清单 → 各舰战斗场次 → 舰船图鉴（首次约 10 秒，之后缓存 7 天）→ 生成统计图表和清单。

## 数据口径

| 项目 | 来源 |
|---|---|
| 在港舰船清单 | `wows/account/info`，`extra=private.port`（需要 access_token） |
| 各舰战斗场次 | `wows/ships/stats`，`battles` 字段（全部模式合计） |
| 船名 / 等级 / 舰种 / 国家 / 类别 | `wows/encyclopedia/ships`（zh-cn，取自官方图鉴） |
| 舰船中文名（区服原名） | yuyuko 百科 `encyclopedia/ship/search`（官方 `zh-cn` 是国服和谐译名，见下） |
| 图鉴外舰船（活动船等） | yuyuko 百科 `encyclopedia/ship/info` |

- 官方 API 的 `zh-cn` 船名是**国服和谐译名**（例如 犮 / 椿 / 鲛 / 鳗），而 `zh-sg` 区服译名官方接口不支持（返回 INVALID_LANGUAGE）。因此舰船中文名默认改用 yuyuko 百科的区服译名（亚服原名，例如 摩耶 / 夕立 / 大和），yuyuko 不可用时自动回退官方译名。

- 「从未开过」= 在港舰船里没有出现在 `ships/stats` 返回记录中的那些（0 场）。
- `ships/stats?in_garage=1` 有时会多返回**已经不在港口**的船（版本回收的试验型战舰、旧活动船 ID 等）。本项目以官方 `private.port`（港口清单）为准，这些船不计入。
- 支持三个官方区服：**亚服**（`api.worldofwarships.asia` / `api.worldoftanks.asia`）、**欧服**（`.eu`）、**美服**（`.com`）。同一个 `application_id` 三服通用；俄服已迁至 Lesta（`api.worldofwarships.ru` 已 301），不在支持范围。
- 令牌约 14 天过期，过期后页面会提示重新授权。

## 命令行版（可选）

`cli/wows_fleet_audit.py`：Python 3.10+，只用标准库。在本地起回调服务接收授权 → 抓数据 → 输出 HTML 报告 + CSV。

```bash
python cli/wows_fleet_audit.py --app-id <你的 application_id>
python cli/wows_fleet_audit.py --app-id <你的 application_id> --realm eu   # eu 欧服 / na 美服 / asia 亚服（默认）
```

默认自动打开浏览器，在 `127.0.0.1:8765` 等回调；输出到 `./wows-report/`。

## 部署到 GitHub Pages

1. 新建仓库，把本目录（`index.html`、`README.md`、`LICENSE`、`.nojekyll`、`cli/`）推上去
2. 仓库 **Settings → Pages → Build and deployment**：Source 选 `Deploy from a branch`，Branch 选 `main` / `/ (root)`，保存
3. 等 1 分钟左右，访问 `https://<你的用户名>.github.io/<仓库名>/` 即可（本项目已部署：<https://akagitietie.github.io/wows-fleet-audit/>）

## 隐私与安全

- 页面没有后端、没有统计脚本、没有外部依赖（无 CDN）
- `application_id`、令牌、图鉴缓存只写入浏览器 localStorage；「清除令牌」可随时删除
- 授权在 Wargaming 官方域名完成，本页接触不到账号密码
- 官方 API 对 Standalone 应用限制约 10 次/秒；本工具每次统计约 13 个请求

## 已知问题 / 备注

- 官方图鉴偶尔缺少个别活动船（例如「远征者」），本工具会自动用 yuyuko 百科补名字；都查不到时显示「未知舰船（ID）」
- 首次统计需要请求约 11 页图鉴（约 10 秒），7 天内走本地缓存
- 若 `ships/stats` 偶尔返回 `504 SOURCE_NOT_AVAILABLE`，属于官方接口不稳定，稍等重试即可

## 作者与致谢

- 作者：救兵鸽
- Wargaming Developer Room（官方 API）
- [yuyuko 百科](https://wows.shinoaki.com/)（舰船资料 / 图鉴外舰船命名）

## License

[MIT](LICENSE)
