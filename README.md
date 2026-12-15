# 多服务器批量巡检工具

一个 Python 编写的命令行运维小工具：读取主机清单，SSH 批量采集各服务器的磁盘、内存、系统负载，超过阈值自动告警并推送到企业微信群机器人，全程日志留痕。

## 功能

- **批量巡检**：主机清单配置化管理（`hosts.json`），逐台 SSH 执行巡检命令
- **三项核心指标**：
  - 磁盘使用率（`df -P /`，POSIX 格式保证单行输出，解析稳定）
  - 内存使用率（`free -m`，按 `(total - available) / total` 计算，排除可回收缓存的干扰，比 used/total 更接近真实内存压力）
  - 1 分钟系统负载（`uptime` 的 load average）
- **阈值告警**：阈值配置化，超标项汇总为一条消息推送，避免告警轰炸
- **故障隔离**：单台主机连接失败不影响其余主机巡检，失败原因带异常类型名，便于区分"机器连不上"与"程序出错"
- **企业微信推送**：告警经群机器人 webhook 推送；未配置 webhook 时优雅降级为本地输出
- **运行留痕**：logging 分级记录（INFO 巡检结果 / WARNING 告警 / ERROR 失败）到 `patrol.log`（UTF-8），paramiko 的连接与认证过程也自动入日志
- **Markdown 巡检报告**：每次巡检结果汇总写入 `report.md`（带时间戳），成功主机列指标与告警，失败主机列原因，可直接归档或贴群里

## 环境要求

- Python 3.8+
- 依赖：`paramiko`（SSH）、`requests`（推送）

```bash
pip install paramiko requests
```

- 被巡检主机需开启 SSH 服务

## 使用方法

1. 复制配置模板并填写真实主机信息（真实配置不进仓库）：

```bash
cp hosts.example.json hosts.json   # Windows 下直接复制改名亦可
```

2. 运行：

```bash
python patrol.py
```

### 配置企业微信告警（可选）

1. 企业微信群 → 群设置 → 群机器人 → 添加机器人，获取 webhook 地址
2. 通过环境变量 `WEBHOOK_URL` 传入（凭据不写入代码，不提交仓库）：

```bash
# Windows cmd（set 只对当前窗口生效，须在同一窗口运行脚本）
set WEBHOOK_URL=https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=你的key
python patrol.py

# Linux / macOS
export WEBHOOK_URL="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=你的key"
python patrol.py
```

未配置时脚本正常运行，仅跳过远程推送。

## 输出示例

```
连接 wsl-ubuntu (127.0.0.1:22) ...
磁盘97% 内存75.1% 负载0.52
[巡检告警] wsl-ubuntu (127.0.0.1)
磁盘使用率 97% 超过阈值 90%
告警已推送到企业微信
连接 离线测试机 (127.0.0.1:2222) ...
[失败] 离线测试机: NoValidConnectionsError: Unable to connect to port 2222 on 127.0.0.1
```

同一主机的多项超标告警合并为一条消息推送；连接失败的主机被隔离，不影响整体巡检。

## 配置说明

`hosts.json` 结构：

```json
{
  "hosts": [
    {"name": "主机名", "ip": "192.168.1.10", "port": 22, "user": "root", "key_file": "C:/Users/你的用户名/.ssh/patrol_key"}
  ],
  "thresholds": {
    "disk_percent": 90,
    "mem_percent": 90,
    "load_per_cpu": 2.0
  }
}
```

## 项目结构

```
├── patrol.py            # 主工具
├── hosts.example.json   # 配置模板（进仓库）
├── hosts.json           # 真实主机配置（gitignore，含凭据）
├── patrol.log           # 运行日志（gitignore）
├── report.md            # 巡检报告（gitignore，运行产物）
├── .gitignore
└── README.md
```

## 设计要点

- **采集 / 解析 / 判断分离**：ssh_exec 只负责拿回原始输出，解析只负责抠数字，main 负责阈值判断与输出，各层职责单一
- **解析防御**：按 `Mem:` 行首定位而非行号硬编码，兼容不同版本 free 的输出；找不到目标行显式抛错，宁可不巡检也不拿错误数据凑数
- **凭据与代码分离**：SSH 采用密钥认证，私钥留在本机、不进仓库；配置里只存私钥路径，webhook 走环境变量，仓库与输出中不含任何凭据
- **健壮性**：SSH 连接与命令执行均带 timeout；finally 保证连接关闭防泄漏；单机异常捕获隔离；告警合并防轰炸
- **可观测**：print 面向实时查看，logging 面向事后审计，双通道互补

## 踩坑记录（开发过程真实遇到的问题）

1. **交互式命令挂起**：巡检命令里用 `top` 会进入交互界面不退出，批量执行必须用非交互形式（如 `top -bn1`）或改用 `ps`/`uptime`
2. **静默失败最难查**：`startswith("Men:")` 拼错一个字母，循环永远匹配不上且不报错——多主机场景下甚至会沿用上一台的旧数据造成"数据串台"。防御：查找前变量置 None，找不到显式抛错
3. **复制粘贴改一半**：字典创建时叫 `metrics`，引用处仍是旧的 `metrice`，运行时 NameError。防御：改名用 IDE 的重命名重构（Shift+F6）一次改全，写码时留意未定义变量的红色波浪线
4. **告警轰炸**：每条超标项单独推送，多台机器多项超标时群消息刷屏。改为单主机告警 `"\n".join()` 合并成一条
5. **Windows 环境变量窗口隔离**：`set` 配置的环境变量只在当前 cmd 窗口生效，换窗口或 IDE 运行读不到；`setx` 永久生效但需重开窗口/重启 IDE
6. **Linux 参数大小写敏感**：`df -p` 与 `df -P` 完全不同，后者才是 POSIX 单行格式
7. **cron 的相对路径陷阱**：任务里的相对路径以"cron 执行时的工作目录"为基准，`cd` 进项目目录只影响后半段命令；日志重定向 `>> cron.log` 写到了 root 家目录而非项目目录，造成"任务跑了却找不到日志"。防御：cron 里所有路径写绝对路径
8. **WSL1 上 cron 静默不执行**：cron 经 PAM 启动任务，`pam_loginuid.so` 在 WSL1 内核不可用导致会话建立失败、任务被拦且无报错（系统日志服务默认未运行）。防御：将该行改为 `session optional pam_loginuid.so`；排障用 `cron -f -x sch,proc,pars` 前台调试看决策过程

## 后续计划

- [x] ThreadPoolExecutor 并发巡检，多主机同时采集
- [x] SSH 密钥认证替代密码，配置文件中不再存密码
- [x] Markdown 巡检报告输出
- [x] crontab 定时巡检（每天 8:00 自动跑）

## 定时巡检（crontab）

在 Linux 侧 `crontab -e` 添加（路径一律绝对路径，环境变量随任务自带）：

```
0 8 * * * cd /root/patrol && . /root/patrol/env.sh && .venv/bin/python patrol.py >> /root/patrol/cron.log 2>&1
```

- `. env.sh`：cron 不继承登录会话的环境变量，把 `export WEBHOOK_URL=...` 放进权限 600 的环境文件，任务开工前 source
- `>> cron.log 2>&1`：cron 没有屏幕，stdout 与 stderr 都要落文件，否则失败无迹可查
- 验证：临时改 `*/1 * * * *` 每分钟触发，看 cron.log 与报告时间戳，确认后改回正式时间