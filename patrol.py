# -*- coding: utf-8 -*-
"""
多服务器批量巡检工具
读取主机清单, SSH 密钥认证并发采集磁盘/内存/负载,
超阈值告警推送企业微信, 结果汇总输出 Markdown 巡检报告
"""

import json
import paramiko
import os
import requests
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

logging.basicConfig(
    filename="patrol.log",
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    encoding="utf-8",   # Windows默认编码不是UTF-8, 不写这个中文日志会乱码
)

#配置环境变量：在CMD命令里面，输入set WEBHOOK_URL=https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=你的新key，临时设置。
def send_alert(text):
    webhook = os.environ.get("WEBHOOK_URL")
    if not  webhook:
        print("未配置 WEBHOOK_URL, 跳过远程推送")
        return
    payload = {"msgtype": "text", "text": {"content": text}}
    try:
        resp = requests.post(webhook, json=payload, timeout=5)
        result = resp.json()
        if result.get("errcode") == 0:
            print("告警已推送到企业微信")
            logging.info("告警已推送到企业微信")
        else:
            print(f"推送失败: {result}")
            logging.error(f"告警推送失败: {result}")
    except requests.exceptions.RequestException as e:
        print(f"推送异常{e}")



def load_config(path="hosts.json"):
    """读主机清单和阈值配置"""
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def ssh_exec(host, command):
    """SSH 到一台主机执行命令, 返回输出文本; 失败抛异常由调用方处理"""
    client = paramiko.SSHClient()
    # 练习环境: 自动接受首次连接的主机指纹。
    # 生产环境应先分发 known_hosts, 用 RejectPolicy 防中间人攻击 —— 面试考点
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        client.connect(
            hostname=host["ip"],
            port=host["port"],
            username=host["user"],
            key_filename=host["key_file"],
            timeout=5,          # 连接超时, 必写
        )
        # exec_command 返回三个流: 标准输入/标准输出/标准错误
        stdin, stdout, stderr = client.exec_command(command, timeout=10)
        out = stdout.read().decode("utf-8")
        err = stderr.read().decode("utf-8")
        return out if out else err
    finally:
        client.close()          # 无论成败都关闭连接, 防止连接泄漏


def main():
    config = load_config()
    with ThreadPoolExecutor(max_workers=10) as pool:
            futures = [pool.submit(patrol_host, host, config["thresholds"]) for host in config["hosts"]]
            results = [f.result() for f in futures ]
    with open("report.md", "w", encoding="utf-8") as f:
        f.write(f"# 巡检报告 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n")
        for r in results:
            if r["status"] == "ok":
                m = r["metrics"]
                f.write(f"## {r['name']}\n- 磁盘 {m['disk']}% | 内存 {m['mem_percent']:.1f}% | 负载 {m['load']}\n")
                f.write(f"- 告警: {'; '.join(r['alerts']) if r['alerts'] else '无'}\n\n")
            else:
                f.write(f"## {r['name']}\n- 状态: 失败\n- 原因: {r['error']}\n\n")


def patrol_host(host, thresholds):
    print(f"连接 {host['name']} ({host['ip']}:{host['port']}) ...")  # 凭据绝不进输出: 控制台/日志/截图都是泄露面
    try:
        output = ssh_exec(host, "df -P / ; echo ===; free -m; echo ===; uptime")
        parts = output.split("===")
        # parts[0] = 磁盘段, parts[1] = 内存段, parts[2] = 负载段
        lines = parts[0].strip().splitlines()  # 第一步: 按行切  .strip()：去掉段首尾的空白/换行（=== 切出来的段边缘常带换行，先扫干净）.splitlines()：按行切成列表，一行一个元素
        # lines = ["Filesystem  1024-blocks ... Mounted on",   ← lines[0] 表头
        #          "rootfs  115247740 ... 97% /"]              ← lines[1] 数据
        cols = lines[1].split()  # 第二步: 只把数据行按空白切列 .split()：按空白把一行切成列
        # cols = ["rootfs", "115247740", "110789536", "4458204", "97%", "/"]
        #  索引:     0          1            2           3         4      5
        disk = int(cols[4].rstrip("%"))  # "97%" → "97" → 97

        mem_lines = parts[1].strip().splitlines()
        mem_cols = None
        for line in mem_lines:
            if line.startswith("Mem:"):
                mem_cols = line.split()
                break
        if mem_cols is None:
            raise ValueError("free输出中未找到Mem行")  # 宁可炸, 不可用错数据
        mem_total = int(mem_cols[1])
        mem_available = int(mem_cols[6])
        mem_percent = (mem_total - mem_available) / mem_total * 100

        load_part = parts[2].split("load average:")[1]
        load = float(load_part.split(",")[0].strip())

        metrics = {"disk": disk, "mem_percent": mem_percent, "load": load}
        alerts = []
        if metrics["disk"] > thresholds["disk_percent"]:
            alerts.append(f"磁盘使用率 {metrics['disk']}% 超过阈值 {thresholds['disk_percent']}%")
        if metrics["mem_percent"] > thresholds["mem_percent"]:
            alerts.append(
                f"内存使用率 {metrics['mem_percent']:.1f}% 超过阈值 {thresholds['mem_percent']}%")
        if metrics["load"] > thresholds["load_per_cpu"]:
            alerts.append(f"1分钟负载 {metrics['load']} 超过阈值 {thresholds['load_per_cpu']}")

        print(f"磁盘{disk}% 内存{mem_percent:.1f}% 负载{load}")

        logging.info(f"{host['name']} 巡检完成: 磁盘{disk}% 内存{mem_percent:.1f}% 负载{load}")
        if alerts:
            msg = f"[巡检告警] {host['name']} ({host['ip']})\n" + "\n".join(alerts)
            print(msg)
            logging.warning(msg)
            send_alert(msg)
        else:
            print(f"{host['name']} 巡检正常")
        return {"name": host["name"],"status": "ok","metrics": metrics, "alerts": alerts}

    except Exception as e:
        print(f"[失败] {host['name']}: {type(e).__name__}: {e}")
        logging.error(f"{host['name']} 连接/巡检失败: {type(e).__name__}: {e}")
        return {"name": host["name"], "status": "failed","error":f"{type(e).__name__}: {e}"}


if __name__ == "__main__":
    main()