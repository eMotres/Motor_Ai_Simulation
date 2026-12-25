# 生产：订单

<!-- scope:full -->
<!-- order_reader -->
订单与生产 **BOM** 中的零件关联。能够打开 **Orders** 标签的成员可以查看订单列表、图纸和收货记录。相关 BOM 行也会显示订单号和采购详情。
<!-- /order_reader -->
<!-- /scope:full -->

<!-- bom_prices -->
**Price / motor** 是 BOM 行每台电机的成本，不是单件价格。在 **Tooling** 中，**Unit price** 是单件价格。**Assembly cost** 是每台电机的单独金额，会计入每台成本并乘以订单数量。
<!-- /bom_prices -->

<!-- prices -->
具有订单价格查看权限的账户可以查看订单采购金额。**Price history** 显示价格变更及原因。制造商看不到生产所有者的利润。
<!-- edit -->
下单后，订单价格即为 BOM 价格，并按 BOM 每台用量换算。此时 BOM 中的价格栏被锁定并显示订单编号：请在订单中更改价格。订单取消或退回草稿后，最后的价格保留在 BOM 中，并可在 BOM 中编辑。
<!-- /edit -->
<!-- /prices -->

<!-- edit -->
**创建并下单。** 在 **BOM** 中选择零件或类别、设置数量，然后选择 **Order this part** / **Make order**。可以暂不选择制造商，并选择 **Not chosen yet – save as draft**。应用会生成可用图纸/模型的 Excel 清单和 ZIP。在 **Place the order** 中检查消息和邮件预览。**Place, post the message and send the e-mail** 会记录订单并发送预览中的邮件；**Place and post the message** 会记录订单但不发送邮件。选择其中一个操作前不会发送内容。即使供应商尚未保存邮箱，也可以在预览的 **To** 中输入地址后发送邮件。

**制造商。** 生产中没有单独的制造商管理页面。在 **BOM** 下选择零件后打开的订单面板中，**+ Add manufacturer**（+ 添加制造商）可将公司加入本生产的列表，并保存到 Directory 供管理员审核；**Remove from this production**（从本生产中移除）可将在此添加的公司移出列表，已生成的订单仍保留该公司。已保存公司的资料（名称、联系人、邮箱）由管理员修改：请提议创建工单，写明公司和需要更正的内容。

**请助手准备订单。** 在此对话中写明需要什么，例如“为 4 台电机订购 CNC 零件”或“订购所有尚未订货的零件”。应用会在 BOM 中找到相应条目并显示一张卡片：每台数量、备品、已知的供应商、没有图纸的条目，以及已在其他订单中的条目。库存会显示，但不会扣减。按 **Create the draft**（创建草稿）只会生成订单草稿，不会发送任何内容；之后在 **Orders** 中修改和下单。“取消订单 PO-...”或“下单”会打开该订单，由本人在那里按下按钮。

**激光排版。** 铜板和 FR4 绝缘件会按材料和厚度进行排版。定子和转子叠片不会参与此激光切割排版。缺少厚度或有效 DXF 的零件会阻止其材料组排版；排版在后台运行，**Make nesting again** 可重新尝试。

**草稿明细。** 使用 **Add position** 添加零件，使用 **Remove** 删除行。更改数量后，请先选择 **Save changes** / **Save positions** 再继续。已下单订单的明细不可编辑；只有尚未付款且未收货的订单才可使用 **Revert to draft**。

**订单状态。** **Mark as ordered** 会将制造商、日期、数量和订单号写入采购状态。**Mark as paid** 只是状态标记。**Cancel order** 需要填写原因，取消的订单仍保留在列表中。**Delete draft** 只会删除草稿。

**发送给供应商。** 下单后，**Send to supplier** 会打开预览，显示收件人、抄送、主题、正文、文件及发送方式。检查预览后选择 **Send**；再次发送时需要通过 **Send again** 确认。邮件服务失败或不可用不会撤销已下订单。文件包使用当前版本。

获准的订单编辑者可根据订单状态创建、编辑、下单、标记付款、取消或删除订单。**Fill from invoice** / **Upload invoice (PDF, xlsx, photo)** 会提取并建议订单值；请先检查，再选择 **Confirm selected** 或 **Confirm all** 应用。标记为 **Matched by name: check** 的行需要核对；未匹配的行不会应用。
<!-- /edit -->

<!-- scope:full -->
<!-- order_reader -->
<!-- receipt_editor -->
**收货。** 使用 **Receive** 记录每次收货的总数量、接收数量和拒收数量；接收数量与拒收数量之和必须等于总收货数量。
<!-- /receipt_editor -->
<!-- /order_reader -->
<!-- /scope:full -->

<!-- scope:full -->
**谁能做什么。** 生产的所有者和管理员可以做一切。被授予订单权限的指定制造商（OEM）成员也可以创建、修改、下单、标记付款、取消和删除订单。其他成员只能在其权限范围内查看。如果提问者无法执行某项操作，请说明谁可以；绝不承诺权限块不允许的操作。
<!-- /scope:full -->
