# Gfriends Inputer 一键导入工具
适用于 Emby/Jellyfin 的媒体服务器头像导入工具，[Gfriends 女友头像仓库](https://github.com/gfriends/gfriends) 衍生项目。
> *There is no correlation between this repo and Korean girl group GFRIEND.*

## 目录
* [快速开始](#快速开始)
* [进阶说明](#进阶说明)
   * [使用 AI 精准裁剪头像](#精准裁剪头像)
   * [刮削演员个人信息](#刮削演员个人信息)
   * [定时自动运行](#定时自动运行)
   * [导入本地头像](#导入本地头像)
   * [自定义头像来源](#自定义头像来源)
   * [第三方刮削工具](#第三方刮削工具)
* [许可证及法律信息](#许可证及法律信息)

## 快速开始
#### 1. 下载并解压
请在 [Release](https://github.com/gfriends/gfriends-inputer/releases) 下载并解压 Gfriends Inputer 程序压缩包。<br>
*提示：程序可以连接**远程**媒体服务器，因此请选择自己顺手的系统。*

#### 2. 获取媒体服务器 API 密钥
进入 Emby / Jellyfin 控制台，`高级` — `API 密钥`  — `新 API 密钥` ，根据提示即可生成 API 密钥。

#### 3. 编辑配置文件并运行
**Mac / Windows 用户** 直接运行可执行程序 `Gfriends Inputer.exe` <br>
**Linux 用户** 打开命令终端：运行 `chmod +x "Gfriends Inputer"` 来赋予权限，然后执行 `./"Gfriends Inputer"` 启动程序

程序首次运行将自动生成配置文件 `Config.ini`，配置文件的必填项为 `媒体服务器的地址` 和获取的 `API 密钥`。

*提示：v2.x 旧版本的 Mac/Linux 配置文件在用户根目录，常见在：`/Users/username/`、`/home/username/`、`/root/`*

```
CLI 命令: "Gfriends Inputer" [-h] [-c [CONFIG]] [-q] [-v]

选项说明:
  -c [CONFIG], --config [CONFIG]
                        指定配置文件路径，默认为运行目录。
  -h, --help            显示本帮助信息。
  -q, --quiet           开启静默模式，不打印任何信息。
  --skip-update         跳过更新检查，强制运行旧版本。
  --debug               输出调试日志，即使配置文件未开启调试模式。
  -v, --version         显示当前版本。
```

您亦可在 Python 3.6 及以上版本环境下直接运行源码
```
git clone https://github.com/gfriends/gfriends-inputer.git
cd ./gfriends-inputer
pip install -r requirements.txt
python3 "./Gfriends Inputer.py"
```

## 进阶说明

按需完成进阶配置有助于提升使用体验。

### 【精准裁剪头像】

仓库中的头像可能尺寸不标准，媒体服务器会自动拉伸使头像变形，这时需要裁剪头像。虽很少遇到这种情况，但为避免裁剪到演员面部，您应当配置 AI 精准裁剪。

**1. OpenCV DNN AI**<br>
*Gfriends Inputer v3.0 及后续版本支持*

默认开启，无需配置。[OpenCV](https://opencv.org/) 提供本地无感知的人脸识别，兼具准确度与速度且无需联网。

**2. 百度 AI**<br>
*Gfriends Inputer v2.7 及后续版本支持*

> *此服务需使用中国大陆居民身份证进行实名认证、并理解同意百度智能云的 [服务协议](https://cloud.baidu.com/doc/Agreements/s/yjwvy1x03) 、[隐私政策](https://cloud.baidu.com/doc/Agreements/s/Kjwvy245m) 以及百度AI开放平台的 [服务协议](https://ai.baidu.com/ai-doc/REFERENCE/kk3dwjg7d)。*

您可以在通过如下途径申请相关 API：
1. 访问 https://ai.baidu.com 百度 AI 开放平台，登录并进入控制台。
2. 进入 “人体分析” —— “创建应用”，按要求填写表单，并勾选 “人体分析” 接口。
3. 进入 “人体分析” —— “管理应用”，获取 `BD_App_ID`、`BD_API_Key`、`BD_Secret_Key`，并编辑配置文件中 `百度AI API` 部分。

### 【刮削演员个人信息】
*Gfriends Inputer v3.0 及后续版本支持*

仅需在配置文件中开启。程序会在下载头像后，顺便搜索女友的个人信息（生日、三围、身高等），然后一并导入服务器。

`Get_Intro` 填写数据源名称（逗号分隔，按顺序抓取），留空则不搜索：前面的源查到即停，明确未收录时自动切换下一个源；请求失败（超时、被 Cloudflare 拦截等）不会记录为"未收录"，下次运行会重试。

- `xslist` —— XSlist。该站已启用 Cloudflare 质询，需要先部署 [FlareSolverr](https://github.com/FlareSolverr/FlareSolverr) 并填写配置项 `FlareSolverr_Url`（默认 `http://localhost:8191`）。
- `erodougazo` —— erodougazo.com。

示例：`Get_Intro = erodougazo,xslist` 表示先查 erodougazo，未收录再查 XSlist。

`Intro_Mode` 控制抓取方式（类似头像导入的 `OverWrite`）：

- `0` —— 仅新增（默认）：只为没有信息记录的演员抓取，已成功/已记录未收录的都跳过。
- `1` —— 重试失败：之前未查到或抓取失败的演员重新尝试，已成功的仍跳过。
- `2` —— 全部覆盖：忽略记录，所有演员强制重新抓取并覆盖服务器上的信息。

`Intro_Fields` 控制人物简介（备注）中显示的字段及顺序，逗号分隔、可自由增删，默认 `三围,身高,血型,趣味`。可配置的字段及来源：`三围 / 身高 / 血型 / 趣味 / 别名 / 年龄 / 罩杯 / 生日 / 星座` 为两个数据源都有（星座按生日推断，输出中文）；`出道日期 / 国籍` 仅 xslist 有；`X（X 账号）/ 出身地` 仅 erodougazo 有。字段来源没有时自动跳过。罩杯、生日、国籍、出身地除简介外还会默认写入其他位置：罩杯 → 标签（Tags）、生日 → 生日属性（PremiereDate）、国籍/出身地 → 地区属性（ProductionLocations）。

两个数据源写入服务器的内容已归一，格式与旧版 XSlist 一致：简介按 `三围: B83 / W58 / H88`、`身高: 158cm`、`血型: O`、`趣味: ...` 逐行输出；罩杯统一成字母（`D罩杯` / `Dカップ` → `D`）写入标签；国籍/出身写入 `ProductionLocations`；生日统一成 `YYYY-MM-DD` 写入 `PremiereDate`。只输出上述配置过的字段，源站的其他标签（或站点改版新增的标签）一律丢弃，两个源的输出保持一致。

```
docker run -d --name flaresolverr -p 8191:8191 ghcr.io/flaresolverr/flaresolverr:latest
```

已成功导入过个人信息的演员会记录在 `Getter/intro*.log` 中，下次运行直接跳过，不会重复请求来源网站。如果头像已导入、但信息没有记录（例如上一次运行中断，或开启了 `overwrite = 0` 不覆盖已有头像），再次运行且本次没有头像需要导入时，程序会单独执行一轮「补充个人信息」，只处理尚未记录的演员；中途打断也没关系，已成功的记录都在 `intro*.log` 里。

信息源中明确查不到的演员（例如非 AV 演员）会以 `未找到|演员名` 记进同一个文件，下次运行不再重复查询——否则每次运行都要把这些人重新问一遍。如果希望重新尝试，删掉这些 `未找到|` 开头的行即可。请求失败（超时、被 Cloudflare 拦截、信息源不可用）不会被记录，下次运行会重试。

配置了 `xslist` 时，程序会向 FlareSolverr 申请一个浏览器会话并复用（质询只解一次，后续请求快得多）。若 FlareSolverr 连续 5 次请求失败，程序会自动停用本次运行的信息刮削（头像导入不受影响），已成功的记录仍保留在 `intro*.log` 中，下次运行只补未刮削的部分。因此建议使用 FlareSolverr v2.0 及以上版本，旧版不支持会话复用，会退回逐次请求、速度明显更慢。

### 【定时自动运行】
*Gfriends Inputer v2.6 及后续版本支持*

在首次运行测试无误后，您可以把命令写入 Crontab 任务，来定时后台运行程序。

```
#每天零点运行，不输出日志
0 0 * * * "/home/user/gfriends Inputer"
#周一零点运行，输出日志，并指定配置文件路径
0 0 * * 0 "/home/user/gfriends Inputer" -q -c "/home/user/config.ini"
```

### 【导入本地头像】
*Gfriends Inputer v2.5 及后续版本支持*

程序首次启动时会自动创建 `Avatar` 文件夹（可在配置文件中修改）。将本地头像图片重命名为`演员姓名.jpg`，或将第三方头像包移动至该文件夹。此后，导入工具优先从该文件夹查找并导入头像，本地路径中不存在的则会尝试从 Gfriends 仓库搜索并导入。

### 【自定义头像来源】

在仓库中，可能收录了多张不同来源的同一女友头像。这时，默认根据头像质量及尺寸，自动选优后导入头像。<br>
但是，每个人的喜好不同。比如，有的人可能不喜欢 Graphis 的头像，因为上面有标记女友名。有些人可能不喜欢 EBODY 的头像，因为女友衣着太暴露了。

**1. 手动选择头像**<br>
*Gfriends Inputer v3.0 及后续版本支持*

仅需在配置文件中开启。程序在遇到多头像时，自动下载对应演员的所有头像，您可以手动删除不喜欢的头像。

**2. 厂牌黑名单**<br>
*Gfriends Inputer v2.x 支持*

编辑配置文件的 `厂牌黑名单`，填入厂牌后，相应的头像将不会被获取。具体厂牌名可以在主仓库 [图片来源](https://github.com/gfriends/gfriends#%E5%9B%BE%E7%89%87%E6%9D%A5%E6%BA%90) 或 [`Content`](https://github.com/gfriends/gfriends/tree/master/Content) 目录获取。

### 【第三方刮削工具】
推荐与 Gfriends Inputer 搭配刮削整理项目，神兵利器助您事半功倍。

[Movie Data Capture](https://github.com/yoshiko2/AV_Data_Capture "AV Data Capture")：本地电影元数据刮削器。<br>
  衍生项目：[AVDC GUI](https://github.com/moyy996/AVDC "AVDC GUI")、[MDCx](https://github.com/anyabc/something "MDCx")

[JavScraper](https://github.com/JavScraper/Emby.Plugins.JavScraper "JavScraper")：一个 Jellyfin/Emby 的日本电影刮削器插件，可以从某些网站抓取影片信息。

[Javtube](https://github.com/javtube/jellyfin-plugin-javtube "Javtube")：另一个为 Jellyfin/Emby 开发的超级好用的 JAV 插件。（部分开源）

[JAVSDT](https://github.com/junerain123/javsdt "JAVSDT")：日本影片标准化工具。（已闭源）

[JAVOneStop](https://github.com/ddd354/JAVOneStop "JAVOneStop")：一站 JAV，All-in-One 的 JAV 处理工具。

*您知道其他相似的开源工具？欢迎提交 issues 告诉我。*

## 许可证及法律信息
本项目授权在 [MIT](https://github.com/gfriends/gfriends-inputer/blob/main/LICENSE) 许可下，此外：

1. 项目仅用于技术、学术交流，严禁用于商业和其他盈利目的。
2. 请自觉遵守当地法律法规，产生的一切后果由用户自行承担。
3. 作者保留最终决定权和最终解释权。

若您不同意上述任一条款，请勿直接或间接使用本项目。
