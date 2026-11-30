// Debrief widget loader for Scriptable: downloads the latest widget code each time (and keeps a copy for offline use).
const fm = FileManager.local(), p = fm.joinPath(fm.cacheDirectory(), "debrief-code.js");
let code;
try { code = await new Request("https://raw.githubusercontent.com/tmolcsan/Debrief/main/widget/Debrief-widget.js").loadString(); fm.writeString(p, code); }
catch (e) { code = fm.readString(p); }
await new (Object.getPrototypeOf(async function () {}).constructor)(code)();
