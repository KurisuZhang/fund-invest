# fund-invest

面向蚂蚁财富（支付宝）场外基金波段 / 做 T 场景的**本地真实持仓成本核算与 LIFO 就近原则复盘看板**。

- **100% 本地私密运行**：Python 3 标准库 + SQLite 本地存储（仓库已包含当前完整账本 `fund-tracker/data/ledger.db` 与原始抓取归档，拉取即可直接使用）。
- **核心算法**：`现金流全额摊薄真实持仓成本（回本净值）` + `LIFO 就近原则自动配对复盘`（支持跨多笔买入合并配对、部分拆仓、清仓周期自动切分与历史全周期一键切换）。
- **多渠道增量导入**：支持多张手机截屏批量拖入 / 连续 `⌘+V` 离线识别（macOS Apple Vision OCR）、Excel / CSV / PDF 解析、手动记账以及 OPPO 互联投屏一键增量同步。
- **行情自动拉取**：内置按基金名称模糊搜索绑定 6 位基金代码，无跨域自动拉取东方财富最新确认净值与历史净值，支持盘中预估净值即时测算。

## 快速开始（macOS）

```bash
# 1. 安装轻量依赖（仅 2 个库）
pip install -r fund-tracker/requirements.txt

# 2. 编译 macOS 原生离线 OCR 与投屏同步工具（首次运行启动脚本也会自动编译）
cd fund-tracker/tools
swiftc -O vision_ocr.swift -o vision_ocr
swiftc -O oppo_crawler.swift -o oppo_crawler

# 3. 启动本地服务（或直接双击根目录的 启动基金看板.command）
cd ..
python3 -m backend.server 8788
```

启动后访问：
- 本机浏览器：`http://127.0.0.1:8788`
- 同 Wi-Fi 下手机浏览器：查看终端打印的局域网地址

## 运行单元测试

```bash
cd fund-tracker
python3 -m unittest discover -s tests -v
```

详细设计思路、财务模型、权限配置与运维排错请阅读：[使用与运维手册.md](./使用与运维手册.md)。
