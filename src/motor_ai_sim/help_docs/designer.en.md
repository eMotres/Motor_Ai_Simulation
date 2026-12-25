# Designer

What it is for: a chat that picks a motor and a propeller from your catalogue for the drone or robot you describe. It is open only for accounts it was opened for.

Controls:
- Describe the task in the field at the bottom: mass, number of motors, battery, propeller size, how long it must run. Enter sends, Shift and Enter starts a new line. The example cards fill in a first question.
- **New conversation** starts afresh; the list on the left keeps the earlier ones (hidden on a phone).
- **Open in Configure** on a proposed motor loads it there.

Results: the steps the assistant took (catalogue, propellers, continuous point, fit, operating point), and cards of the proposed motors with their numbers. The numbers come from stored simulation results only; it does not run a simulation.

Warnings:
- It finds only motors your account may open. If nothing fits, that does not mean that MOTRES cannot build one: start a project in **Projects** with your requirements.
- Its choice is a proposal. Check the operating point in **Configure**.
- The help chat you are reading now is another assistant: it explains the application, and it cannot see that conversation.

Usual order: describe the vehicle, answer the questions, open the proposed motor in **Configure**, try your battery and speed, then start a project.
