实验平台与worker通信协议
第一版mock平台只做以下几个请求接口
请求方式	API	用途
POST	/api/tasks/claim	领取任务
POST	/api/tasks/{id}/heartbeat	任务续期
POST	/api/tasks/{id}/complete	提交成功或失败结果