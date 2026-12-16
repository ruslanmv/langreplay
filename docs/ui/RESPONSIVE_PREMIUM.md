# Classic and Premium appearance

This optional, free presentation mode is not a paid tier or a second application. Classic remains the default. Choose **Account and appearance → Appearance** to switch between Classic and Premium; the setting is kept in localStorage for this browser. Light, dark and system theme preferences remain independent. Switching never changes the active project, route, trace evidence, evaluation, approval or permissions. No server API, framework, CDN, tracking or new runtime dependency is introduced.

| Surface | Desktop | Tablet / phone |
| --- | --- | --- |
| Navigation | Persistent sidebar | Compact top navigation with horizontal scrolling and account menu |
| Cases, runs, builds | Dense tables | Independently scrollable tables preserving all columns |
| Case comparison | Side-by-side original and candidate | Stacked labelled steps and answers below 540px |
| Flow Studio | Graph + inspector and architect | Graph, inspector and architect in vertical order; explicit zoom controls |
| Documentation | Sidebar + content | Search and contents above article |
| Appearance | Classic or Premium, light/dark/system | Same choices, no viewport-specific data model |

The shared responsive stylesheet improves both modes. Premium uses the same semantic components with refined surfaces, spacing, typography, and focus styles. Green/red remain reserved for measured states; changed behavior is neutral and unavailable evidence is not represented as a pass. Existing masking and loopback server security remain unchanged. The UI can be used on a narrow desktop browser or a mobile-sized viewport. Access from a physical remote phone is not enabled by these changes; the current server is intentionally loopback-only.

## Acceptance and future work

Run the existing Python suite and the optional browser smoke test (see scripts/check_responsive_ui.py). Review at 360, 390, 768 and 1440 CSS pixels in both themes and appearances. Confirm no outer horizontal overflow; tables scroll independently; the navigation, account menu and appearance choice remain available; the comparison retains both sides; Flow Studio remains usable; keyboard shortcuts, focus, contrast and reduced motion continue to work. Review real mobile Safari and Android Chrome manually before claiming full device compatibility. Pinch zoom, responsive graph inspector tabs, richer card layouts, accessibility audit, and authenticated remote hosting are separate future work.

No fake product metrics, external analytics scripts, or paid gating. Premium is a local appearance preference, not a feature entitlement.
