# Cost

What it is for: a quick estimate of what the active material of the loaded machine is worth. Administrators only.

Controls:
- **Price assumptions**: copper, magnet, electrical steel and shaft steel per kilogram, and a flat amount for labour. They are for this estimate only and are not stored.
- **Reset to defaults** restores the standard values.
- **Re-estimate** calculates again; a changed assumption does it by itself.

Results: a table with mass, unit value and amount of each material, a bar with their shares, the active mass and the **Total**. The masses are the same as on the Electromagnetic 2D page.

Warnings:
- Active material only: no housing, bearings, electronics, insulation, tooling or work beyond the flat amount. It is not what a finished motor costs, and it must not be passed to a customer.
- It follows the machine that is loaded now. After a change in Geometry look at the masses again.
- Real part prices of a production are kept in **Production**, in the parts list and in Orders, not here.

Usual order: load the motor, check the assumptions, read the shares, then compare a variant with less magnet or copper.
