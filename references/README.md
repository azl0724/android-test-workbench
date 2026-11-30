# 参考源码

本目录保存三个上游仓库在指定提交的完整源码，可在 GitHub 中浏览、搜索和比较。上游许可证和第三方归属信息随原始文件保留。采用代码或素材时，请查看对应组件及文件的许可声明。

| 本地源码 | 参考组件 | 版本 | 上游固定提交 | 文件数 |
| --- | --- | --- | --- | ---: |
| [appium/](appium/) | `packages/appium` | 3.9.0 | [`2c2820242ffdbc450025d4963cff7b17a7e5a7d3`](https://github.com/appium/appium/commit/2c2820242ffdbc450025d4963cff7b17a7e5a7d3) | 967 |
| [appium-uiautomator2-driver/](appium-uiautomator2-driver/) | `.` | 8.7.3 | [`f48e7591b63ba7ff95b793f54bb8fe4da67c6293`](https://github.com/appium/appium-uiautomator2-driver/commit/f48e7591b63ba7ff95b793f54bb8fe4da67c6293) | 158 |
| [appium-android/](appium-android/) | `packages/uiautomator2-server` | 10.7.6 | [`31de0505539af35602cbe62519d95702702b8195`](https://github.com/appium/appium-android/commit/31de0505539af35602cbe62519d95702702b8195) | 2,290 |

对设备端服务，版本号来自 `packages/uiautomator2-server/package.json`，同时保留该上游单仓库的其他组件。

## 校验原始文件

在项目根目录执行下列命令。每个输出都是一个 Git tree ID，包含该目录下全部文件的内容、名称和 Git 文件模式。它与上游提交的根 tree ID 相同。

| 校验命令 | 上游 tree ID |
| --- | --- |
| `git rev-parse HEAD:references/appium` | `ea8334567a260e143baca6436b4631f90811cfd4` |
| `git rev-parse HEAD:references/appium-uiautomator2-driver` | `e606d9ca2f9eb282e066adcf84bb58ef9a771767` |
| `git rev-parse HEAD:references/appium-android` | `c27cc3d97f229bc91233a6b05ff20c38e2c463c6` |

Windows 检出时可按本机 Git 配置转换换行或显示符号链接。上述命令以提交中的 Git 对象为准。
