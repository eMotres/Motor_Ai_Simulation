# 生产：标签页

<!-- scope:full -->
标签页会根据您在生产中的访问权限显示。

- **3D**：选择零件或装配步骤以查看可用模型；拖动可旋转，滚动可缩放，按 **Home** 可适应视图。
- **Specification**：在电机生产中查看电机规格；**Download table**（下载表格）可将其保存为 Excel 文件（.xlsx）。使用测试表控件下载测试表；使用嵌入的 Configure 视图检查拟议配置。此处不能编辑规格值。
<!-- order_reader -->
- **Orders**：查看生产订单。<!-- edit -->订单编辑者可以创建草稿、编辑草稿位置、记录商店采购或管理订单状态。离开前如有未保存的草稿更改，页面会提示。<!-- /edit -->
<!-- /order_reader -->
<!-- order_reader -->
- **Quotes**：查看供应商报价状态和数量。<!-- edit -->比较报价金额、数量阶梯、交期、最小订购量、工装费用和有效期。选择 **Copy to cost** 可将所选单价应用到零件成本行。<!-- /edit -->
<!-- /order_reader -->
- **Tooling**：查看工装/夹具总数量及其图纸或 STEP 模型。
- **Assembly process**：展开或折叠 **Assembly Graph**，调整视图缩放，并选择步骤查看工艺章节、文档和零件。工艺文档可在线查看或下载为 PDF。
- **Timeline**：使用 **Month**、**Week** 或 **Day** 缩放；可筛选 **Only Late / At Risk parts**，或下载 PNG。<!-- editor -->工作人员可冻结排期基线。<!-- /editor -->
- **Documents**：按名称或零件搜索；按主题、零件或版本筛选；使用 **New since** 链接查看近期文件。当前文件用于实际工作；已被取代的文件仅供参考。工厂成员可逐个下载可访问的文件，也可使用 **Download all (ZIP)**。
- **Certification**：查看生产的证书和证据。<!-- editor -->生产编辑者可添加或更新证据。<!-- /editor -->
- **Checklist**：查看自动生成的生产检查项，修改项目状态和证据，并将清单导出为 Excel。要求变更后，该项目会返回 **To confirm**。
- **Tests**：在 **Parameters**、**Free-run** 和 **Loads** 之间切换，查看静态测量、空载运行和负载测试。
- **Discussion**：打开常规或零件讨论串、添加消息或回复消息。<!-- editor -->生产编辑者可解决或重新打开备注。<!-- /editor -->
- **Changes**：查看已发布版本的摘要和文件。<!-- editor -->生产编辑者可以使用 **Review and send revision {rev}** 发布版本，然后在预览中选择 **Publish {rev}** 或 **Publish {rev} and mail now**。版本会立即发布；通知通常在每日摘要中发送，立即邮件操作会在可用时请求立即发送。<!-- /editor -->成员可以确认版本。

此浏览器会记住上次打开的标签页。如果此账户有待答复的文件或变更，标签页上方可能会显示个人 **To confirm** 面板。<!-- editor -->生产编辑者可展开版本状态行，查看每位成员的答复和不同意原因。<!-- /editor -->
<!-- /scope:full -->

<!-- scope:parts -->
在您账户可用的标签页中，**BOM** 显示可访问的零件，**Documents** 显示可访问的文件；**Checklist**、**Discussion** 和 **Changes** 显示适用的生产信息。

<!-- own_quotes -->
在 **Quotes** 中为分配给自己的零件录入或更新报价：填写数量阶梯、币种、交期、最小订购量、工装费用、有效期和备注，然后选择 **Save**；保存后可附加报价文件。在 **My orders** 中，对相应行使用 **Enter price** 或 **Edit**。**Import quotation file** 会提取文件内容供检查；确认后才会保存。使用 **Submit prices** 将已录入价格提交到订单；价格变更后可选择 **Submit again**。
<!-- /own_quotes -->
<!-- /scope:parts -->


