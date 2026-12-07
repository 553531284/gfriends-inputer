#!/usr/bin/env bash
# Gfriends Inputer 打包脚本（Linux / Windows 均在各自平台执行本脚本）
# 用法：
#   ./build.sh          打包当前平台单文件可执行程序
#   ./build.sh clean    清理打包产物
set -euo pipefail
cd "$(dirname "$0")"

if [ "${1:-}" = "clean" ]; then
    rm -rf build dist dist.tmp "Gfriends Inputer.spec"
    echo "√ 已清理打包产物"
    exit 0
fi

python -m pip install --quiet -r requirements.txt pyinstaller

# -F 单文件；--collect-all grapheme 为 alive_progress 的依赖
# --noupx：spec 默认 upx=True，一旦构建环境里装了 upx，PyInstaller 会压缩并改写
# ELF，归档偏移随之失效，运行时就会出现 "decompression resulted in return code -3"。
# 这里强制关闭，保证不同机器上产出的包一致。
# 清理上一次构建留下的中间产物（build\、*.spec）
rm -rf build "Gfriends Inputer.spec"

# 同时先输出到 dist.tmp，构建成功后再替换 dist/ 中的旧产物。
rm -rf dist.tmp
pyinstaller -F "Gfriends Inputer.py" --collect-all grapheme --noupx --distpath dist.tmp

# 单文件模式下本地 AI（Size_Fix = 3）仍从 .\Lib 读取 OpenCV 模型，
# 需与 exe 放在同级目录。此处与 .github/workflows/main.yml 保持一致。
mkdir -p dist/Lib
cp Lib/opencv_face_detector_uint8.pb Lib/opencv_face_detector.pbtxt dist/Lib/

# 构建成功后再一次性替换 dist 中的旧产物
mv -f dist.tmp/* dist/
rm -rf dist.tmp

echo "√ 打包完成，产物位于 dist/ 目录"
