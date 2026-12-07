"""Run the robot with a Windows notification-area icon."""
import os
import ctypes
import subprocess
import sys
import threading
from pathlib import Path
from logging.handlers import RotatingFileHandler
import logging
import pystray
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent
mutex = ctypes.windll.kernel32.CreateMutexW(None, False, 'Local\WecomTaskRobotTray')
if ctypes.windll.kernel32.GetLastError() == 183:
    sys.exit(0)

logger = logging.getLogger('robot')
logger.setLevel(logging.INFO)
handler = RotatingFileHandler(ROOT / 'robot-background.log', maxBytes=5_000_000, backupCount=3, encoding='utf-8')
logger.addHandler(handler)
image = Image.new('RGB', (64, 64), '#19634f')
draw = ImageDraw.Draw(image)
draw.rounded_rectangle((12, 16, 52, 49), radius=8, fill='white')
draw.ellipse((21, 27, 27, 33), fill='#19634f')
draw.ellipse((37, 27, 43, 33), fill='#19634f')
process = subprocess.Popen(
    [sys.executable.replace('pythonw.exe', 'python.exe'), '-u', str(ROOT / 'app.py')],
    cwd=ROOT, env={**os.environ, 'PYTHONIOENCODING':'utf-8'}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    creationflags=subprocess.CREATE_NO_WINDOW,
)
def show_log(icon, item):
    subprocess.Popen(['notepad.exe', str(ROOT / 'robot-background.log')])
def stop(icon, item):
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
    icon.stop()
icon = pystray.Icon('中台事项管理', image, '中台事项管理：运行中', menu=pystray.Menu(
    pystray.MenuItem('查看运行日志', show_log),
    pystray.MenuItem('退出机器人', stop),
))
def monitor():
    for line in iter(process.stdout.readline, b''):
        text = line.decode('utf-8', errors='replace').rstrip()
        logger.info(text)
        if 'Authentication successful' in text:
            icon.title = '中台事项管理：企微已连接'
    icon.title = '中台事项管理：已停止，请查看日志'
threading.Thread(target=monitor, daemon=True).start()
icon.run()

