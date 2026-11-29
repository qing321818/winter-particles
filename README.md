# 冬日粒子 · Winter Particles

用手势点亮圣诞树的 macOS 粒子动画。程序用 Python 和 OpenGL 实时绘制场景，通过本机摄像头和 MediaPipe 识别手势。

![彩色粒子组成的“圣诞节快乐”悬在紫色银河环和圣诞树上方](docs/christmas-tree.png)

## 快速开始

- Apple 芯片 Mac，macOS 12 或更高版本。
- arm64 版 [Python 3.15](https://www.python.org/downloads/)。首次启动会创建独立虚拟环境并安装依赖，需要联网。
- 使用摄像头需要 Xcode Command Line Tools。如果尚未安装，在终端运行 `xcode-select --install`。首次开启摄像头时，程序会编译 Swift 摄像头组件、下载手势模型并请求摄像头权限。

下载并解压项目，在项目目录打开终端，然后运行：

```sh
python3.15 winter_particles.py
```

也可以用 `--size 1280 820` 指定窗口大小，或用 `--camera 1` 选择第二个摄像头。

## 手势与按键

1. 按 **C** 开启摄像头。依次比出 **3、2、1**，再握拳显示 **0**。
2. 用刚才握拳的手摊掌，粒子会沿螺旋长成圣诞树。
3. 等树长成，再依次比出 **3、2、1**。数字在树右侧切换，随后在中央聚成渐变粒子祝福。彩色烟花在背景绽放。祝福居中停留 **5 秒**后上移，圣诞树在下方重新出现。

| 按键或手势 | 功能 |
| --- | --- |
| **C** | 开启或关闭摄像头 |
| **空格** | 散开或汇聚粒子 |
| **F** | 切换全屏 |
| **R** | 从爱心重新开始 |
| **O** | 更换树上的照片 |
| **捏合** | 在圣诞树上选取照片挂件 |
| **摊掌 / 握拳** | 散开 / 汇聚粒子。摊掌移动可调整视角 |

![蓝色和粉色烟花围绕居中的彩色粒子祝福](docs/greeting.png)

## 源码与许可证

`winter_particles.py` 包含粒子渲染、手势流程和界面。`camera/` 包含 Swift 摄像头采集组件和授权信息。摄像头画面在本机用于识别和预览。虚拟环境、模型和编译后的组件默认保存在 `~/Library/Application Support/Winter Particles/Python 3.15/`。

项目源码采用 [MIT 许可证](LICENSE)。[Pygame Community Edition](https://github.com/pygame-community/pygame-ce)、[ModernGL](https://github.com/moderngl/moderngl)、[glcontext](https://github.com/moderngl/glcontext) 和 [MediaPipe](https://github.com/google-ai-edge/mediapipe) 由程序按需安装，各自适用上游许可证。手势模型来自 [Google MediaPipe Hand Landmarker](https://ai.google.dev/edge/mediapipe/solutions/vision/hand_landmarker)。
