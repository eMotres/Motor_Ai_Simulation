# 生产：BOM

<!-- scope:parts -->
打开 **BOM** 可查看您账户可访问的零件。点击一行会在表格下方打开零件卡片，其中有零件详情、当前图纸和模型、关联文档及讨论。您可见的列含义如下：

- **#**：行号。
- **Title**：零件名称；选择后会打开零件卡片。
- **Type**：零件类型：**Made**、**Purchased**、**Consumable** 或 **Sub-assembly**。
- **Per motor**：每台电机使用的数量。
- **Order qty**：本生产批次需要的零件数量。
- **Procurement**：当前采购状态。
- **Ordered**：已记录的下单日期。
- **Due**：需要日期；未设置时，显示记录的到期日期。
- **Received**：已接收合格数量达到需求时的日期；悬停可查看收货数量。部分收货时保持空白。
- **Material / finish**：零件材料和表面处理。
- **Coating**：可用时显示的涂层值或类别。

<!-- own_quotes -->
在 **Quotes** 中录入或更新自己分配零件的报价。填写数量阶梯单价、币种、交期、最小订购量、工装费用、有效期和备注，然后选择 **Save**；也可附加报价文件。在 **My orders** 中使用 **Enter price** 或 **Edit**。**Import quotation file** 会提取文件内容供检查，确认前不会保存。使用 **Submit prices** 提交该订单已录入的价格；价格变更后使用 **Submit again**。您的报价仅您本人和 MOTRES 可见。
<!-- /own_quotes -->
<!-- /scope:parts -->

<!-- scope:full -->
生产页面的 **BOM** 还会显示数量、材料和采购进度。上方的 **Order qty** 控件是本次生产订单中的电机数量。表格中的 **Order qty** 是该批次需要的零件数量：普通行按 **Per motor** 乘以 **Order qty** 计算；标记为 **per order** 的行则使用一次性批次固定数量。更改 **Order qty** 会重新计算普通行总数，但不会更改按订单计量的数量或 Tooling 清单。

在零件上选择 **Show in 3D**，可在 **3D** 标签页中打开它。

采购列说明：

- **Procurement**：**Received** 表示已接收数量达到所需数量；**Partial** 表示已有部分接收数量，但尚未满足需求；**Late** 表示预计到货日期早于今天；**At risk** 表示预计到货日期晚于需要日期；**Confirmed** 表示已记录供应商日期；**Ordered** 表示已记录下单日期；**To order** 表示已到下单日期但尚未下单；**Not ordered** 表示剩余需求尚未到下单时间。以网店订单登记的采购会计入其行中所指定的零件：**Partly ordered** 表示已采购数量少于所需数量；状态下方的数字为已订购 / 所需数量，将指针停在状态上可查看各笔采购。已取消的网店订单不计入。
- **Ordered**：记录的下单日期。
- **Due**：需要日期；未设置时，显示记录的到期日期。
- **Received**：收货日期；将鼠标悬停在日期上可查看收货数量详情。

工装和夹具请查看 **Tooling** 标签。该清单中的数量是总数量，不随 **Order qty** 变化。

<!-- order_reader -->
**请助手查缺。** 在此对话中询问“还有什么没订？”“磁钢还差哪些没订？”或“哪些零件没有图纸或供应商？”。答复按原因分组列出 BOM 和工装清单中的零件，例如 **In no order**（不在任何订单中）或 **No drawing**（没有图纸）。有下单权限的人还会在列表下方看到 **Prepare a draft order**（准备订单草稿）。
<!-- /order_reader -->
<!-- /scope:full -->

<!-- bom_prices -->
电机 BOM 中的 **Price / motor** 是该行每台电机的成本，即单件价格乘以 **Per motor**。它不是单件价格。对于 **per order** 行，成本行不会乘以电机台数。**Line total ({count} pcs)** 是生产订单的行金额：普通行按已存储的每台成本乘以 **Order qty** 计算；**per order** 行则显示一次已存储的批次金额。**Currency** 和 **Note** 描述该成本行。单独的 **Assembly cost** 汇总项是每台成本，并计入每台总成本。

在 **Tooling** 中，**Unit price** 是单件价格，**Line total (qty x price)** 按工装数量计算。
<!-- /bom_prices -->

<!-- edit -->
要从 BOM 行下单，请选择零件、设置数量，然后使用 **Order this part** / **Make order**。草稿位置可以修改并保存；下单后会写入采购状态。
<!-- /edit -->



