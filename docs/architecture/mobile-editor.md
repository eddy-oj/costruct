# Mobile editor policy

Costruct2 uses the same lean project, board, node, edge, and version data on
desktop and mobile. Mobile behaviour is a presentation and input policy; it
does not introduce mobile copies of canvas objects or a second editor model.

At 640 CSS pixels and below:

- secondary project actions move into a labelled compact menu;
- page switching moves into the Explorer, where one tap opens a board;
- explorer and version history become unpinned, full-width panels;
- the tool rail becomes a safe-area-aware horizontal strip with 44px targets;
- zoom in and out remain immediately available with larger touch targets, while
  fit, 2D/3D, and camera-angle controls open from the compact action menu;
- the floating AI launcher is the only mobile AI entry point, and selection
  controls avoid the device safe area;
- a touch on blank canvas pans, while existing object touch-drag remains
  available; and
- two touches pan and zoom around their live midpoint, committing one camera
  history step when the gesture ends; and
- a stationary single-finger long press opens the same bounded canvas action
  menu as right-click, while movement or a second touch cancels the timer.

The browser acceptance journey runs at 390×844 with mobile and touch emulation.
It verifies the compact action menu, one-tap page switching, camera panel and
panel bounds, tool target sizing, a real
Chrome DevTools Protocol pinch that advances the committed camera revision,
and a real long press whose context actions retain 44px touch targets. The
gesture math also has deterministic unit coverage for midpoint anchoring,
translation, scaling, and zoom limits.

Before public launch, validate screen-reader navigation, virtual-keyboard
resizing, orientation changes, and representative iOS and Android devices.
