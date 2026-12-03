// The shell's own words: the tray, notifications, the starting and diagnostics pages. Everything
// else is the web UI, which has its own i18n layer. Chinese when the system asks for it, else English.
import { app } from "electron";

const en = {
  open: "Open Banyan",
  quit: "Quit Banyan",
  starting: "Starting…",
  startingTitle: "Banyan is starting",
  startingBody: "Preparing the database. The first start, or the first one after an update, can take a little while.",
  failedTitle: "Banyan could not start",
  failedTray: "Not running — see the window",
  retry: "Try again",
  openLogs: "Open the logs folder",
  logFile: "Log file",
  dataFolder: "Open the data folder",
  waiting: (n: number) => (n === 1 ? "1 publish waits for you" : `${n} publishes wait for you`),
  nothingWaiting: "Nothing waits for you",
  readyTitle: "Ready to publish",
  readyBody: (title: string, n: number) => (n === 1 ? `“${title}”: 1 platform waits for you` : `“${title}”: ${n} platforms wait for you`),
  expiredTitle: "Account signed out",
  expiredBody: (name: string, platform: string) => `${name} (${platform}) needs to be connected again`,
  updateAvailable: (v: string) => `Banyan ${v} is available — download…`,
  updateAvailableBody: (v: string) => `Banyan ${v} is available. Download it from the release page.`,
  updateReady: (v: string) => `Restart to update to ${v}`,
  updateReadyBody: (v: string) => `Banyan ${v} is downloaded and installs when you quit.`,
  keysOnDiskTitle: "Keys are stored in a file",
  keysOnDiskBody: (path: string) =>
    `This system has no usable keychain, so Banyan's keys are in ${path}. Keep that file private and back it up with your data.`,
  reasons: {
    missing: "The Banyan service is missing from this installation. Reinstall Banyan.",
    port: (port: number) => `Could not listen on 127.0.0.1:${port}; another program may be using it.`,
    timeout: "The Banyan service did not answer within 60 seconds.",
    notWritable: (dir: string) => `The data folder is not writable: ${dir}`,
    keychain: "Could not read Banyan's keys from the system keychain. Unlock the keychain and try again.",
    stopped: "The Banyan service stopped unexpectedly.",
  },
};

const zh: typeof en = {
  open: "打开 Banyan",
  quit: "退出 Banyan",
  starting: "正在启动…",
  startingTitle: "Banyan 正在启动",
  startingBody: "正在准备数据库。首次启动或升级后的第一次启动会稍慢一些。",
  failedTitle: "Banyan 没能启动",
  failedTray: "未运行，详见窗口",
  retry: "重试",
  openLogs: "打开日志文件夹",
  logFile: "日志文件",
  dataFolder: "打开数据文件夹",
  waiting: (n: number) => `${n} 个发布等你处理`,
  nothingWaiting: "没有等你处理的发布",
  readyTitle: "有发布等你确认",
  readyBody: (title: string, n: number) => `「${title}」有 ${n} 个平台等你处理`,
  expiredTitle: "账号登录已失效",
  expiredBody: (name: string, platform: string) => `${name}（${platform}）需要重新连接`,
  updateAvailable: (v: string) => `Banyan ${v} 已发布，去下载…`,
  updateAvailableBody: (v: string) => `Banyan ${v} 已发布，请到发布页下载。`,
  updateReady: (v: string) => `重启以更新到 ${v}`,
  updateReadyBody: (v: string) => `Banyan ${v} 已下载，退出时自动安装。`,
  keysOnDiskTitle: "密钥保存在文件里",
  keysOnDiskBody: (path: string) =>
    `这台电脑没有可用的系统钥匙串，Banyan 的密钥保存在 ${path}。请勿外传，并与数据一起备份。`,
  reasons: {
    missing: "安装包里缺少 Banyan 服务，请重新安装。",
    port: (port: number) => `无法监听 127.0.0.1:${port}，可能被别的程序占用了。`,
    timeout: "Banyan 服务 60 秒内没有响应。",
    notWritable: (dir: string) => `数据文件夹不可写：${dir}`,
    keychain: "无法从系统钥匙串读取 Banyan 的密钥。请解锁钥匙串后重试。",
    stopped: "Banyan 服务意外停止了。",
  },
};

export type Strings = typeof en;

let chosen: Strings | undefined;

/** Call after `ready`: the locale is not known before. */
export function t(): Strings {
  chosen ??= app.getLocale().toLowerCase().startsWith("zh") ? zh : en;
  return chosen;
}

export function htmlLang(): string {
  return t() === zh ? "zh-CN" : "en";
}
