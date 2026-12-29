# 优化

用途：让应用改变电机参数，寻找更好的方案。仅限管理员。

顶部菜单选择方法：**Optimize**（自动搜索）、**Sweep study**（计算所选数值的每种组合）或 **DOE / Importance**（显示哪些数值影响最大）。

控件：
- **Optimization Variables**：“+ Add optimization variable” 列出几何页中标为 Optimizable 的数值、负载角和相电流。每个变量有最小值、最大值，扫描时还有步长。此处可用 **Undo** 和 **Redo**。每种方法保存自己的一组变量。“⚠ die” 表示应用结果会成为另一种冲片。
- Optimize：转矩脉动限值，**Explore** 或 **Refine**，**Run** 和 **Stop**。下面一行说明需要计算多少次。**Fast 2D search** 先用快速求解排序，再对最好的方案做完整计算，只显示和保存完整计算的结果。**Apply DOE importance** 去掉几乎没有影响的数值。
- Sweep study：**Run sweep**，按钮上显示点数。超过 40 个点会很慢。
- DOE / Importance：样本数（至少 10）、当前值附近的范围、**Run DOE**。

结果：Optimize 把当前设计与优化后的设计作对比，并提供 **Apply to design**、更精细计算的校核（**Verify at 6× & apply**）和 **Save as Compare point**。扫描绘制效率与单位质量转矩的关系：点击一个点，然后点击 **Apply**；表格可导出。DOE 为每个变量显示一条柱。**Saved runs** 保存以前的运行。

警告：
- 优化中的工作点是初步数值（步数较少，气隙一层）。报告之前，请用 Simulation 预设重新计算所选设计。
- 优化运行得到的脉动偏低；只能用来排序，不能作为数值使用。
- “Not enough successful points to fit the model”：请扩大范围，或修正无法计算的几何。

常用顺序：用 DOE 看影响，用有影响的数值运行 Optimize，校核最佳点，然后在两个电流下与原设计比较。
