# 工单服务（patchtx 演示仓库）

一个刻意写得很朴素的工单系统：JSON 文件存储、无框架、无第三方依赖。
存在的意义是给 `patchtx` 当靶子——每个补丁都改这里的真实代码，改完要能编译、测试要能过。

```
app/
  config.py      配置（环境变量覆盖）
  models.py      Ticket 实体
  validators.py  入参校验
  repository.py  JSON 文件存储
  service.py     业务逻辑
  api.py         薄 HTTP 层
  cli.py         命令行
tests/
  test_service.py
```
