# 自托管网页和在线研究

## 只发布词云、图表和论文检索

先运行 README 中的 `demo` 或 `fetch`。将生成的 `site/` **里面的文件**一起上传到自己的 Hugging Face 静态 Space 根目录，保留生成的 `README.md` 与 `index.html` 在同一级。网页在浏览器内读取题录、构建词云、搜索和导出 CSV。默认的创新点入口显示服务不可用。[Hugging Face 静态 Space 文档](https://huggingface.co/docs/hub/spaces-sdks-static)

## 为自己的 Space 接入远程 GPU

本流程供运营者部署到自己管理的 Cloudflare 账户和推理主机。网页的公开配置只包含网关地址和验签公钥。邀请码、签名私钥、工作进程凭据和任务回执留在私有环境。

1. 先在推理主机上走通 README 的本机研究流程，安装 `python -m pip install -e '.[research,hosting]'`。为同一个用户设置持久的运行目录、目录快照，以及自己的网页域名。域名使用浏览器访问静态站时的 **origin**，例如 `https://你的账号-你的项目.static.hf.space` 对应的实际英文域名。下面的路径需改成自己的路径。

   ```bash
   export PAPER_ATLAS_HOME="$HOME/.local/share/paper-atlas"
   export PAPER_ATLAS_SNAPSHOT="$PWD/.atlas/full/snapshot"
   export PAPER_ATLAS_SITE_ORIGIN="https://your-account-your-project.static.hf.space"
   python -m paper_trends.atlas_connect
   ```

2. 在自己的服务器终端按提示提供 Cloudflare Workers 管理令牌。此操作会在选定账户创建或更新一个 Worker 及 Durable Object。生成的 `$PAPER_ATLAS_HOME/ideas-private/public-config.json` 包含可随网页发布的参数。下列命令单独导出一份带研究入口的网站。将 `.atlas/connected-site/` 的内容发布到上一步指定的 Space。

   ```bash
   paper-atlas export --snapshot "$PAPER_ATLAS_SNAPSHOT" \
     --ideas-config "$PAPER_ATLAS_HOME/ideas-private/public-config.json" \
     --output .atlas/connected-site
   ```

3. 在推理主机上保持 Qwen 服务和下面的连接进程运行。连接进程从主机主动连接网关，无需把模型端口开放给公网。生产部署可用本机进程管理器在重启后恢复两个服务。邀请码在同一私有目录的 `invite.txt`，由运营者单独分发。

   ```bash
   python -m paper_trends.atlas_idea_worker
   ```

4. 打开网页「方向检索 → 找创新点」，检查服务在线状态。后端关机或忙碌时，新请求会收到不可用或忙碌状态。服务接受的请求返回专属回执，可用来查进度和读取报告。

## 更新目录

`paper-atlas fetch --output <新目录>` 适合跟随公共 Space 的最新快照，也可以定时运行后切换自己的网站目录。每次输出的清单包含实际版本。自采集部署可以单独运行会议和期刊采集器。需要从自己的原始论文归档重新分类时，先安装 `.[research,catalogues,analysis,hosting]`，配置 `PAPER_ATLAS_ARCHIVE`、本地 Qwen 以及与索引匹配的嵌入和重排模型，用 `paper-trends atlas build` 建立原生基线。原生更新程序按基线合并新题录并验证计数，向 Hugging Face 发布时读取运营者显式配置的 `PAPER_ATLAS_HF_REPO`。[分类构建入口](../paper_trends/atlas.py) · [定时更新实现](../paper_trends/atlas_online_update.py)
