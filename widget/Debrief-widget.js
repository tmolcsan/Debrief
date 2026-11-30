// Debrief widget for the free "Scriptable" iPhone app.
// Works on the Home Screen and the Today View (the page to the left of your Home Screen).
// Medium widget shows ~3 topics, large shows ~7. Tap a headline to open the article;
// tap elsewhere on the widget to open the full Debrief app.
//
// ONLY CHANGE THIS LINE - your Debrief web address (ending with a slash):
const APP_URL = "https://YOUR-GITHUB-USERNAME.github.io/debrief/";

const C = {
  bg: new Color("#FAF8F4"), ink: new Color("#1C1C1E"), ink2: new Color("#4A4A4F"),
  muted: new Color("#8A877F"), accent: new Color("#2E4A6B"), rule: new Color("#E7E3DA"),
};
const family = config.widgetFamily || "large";
const MAX = family === "large" ? 7 : family === "medium" ? 3 : 1;

async function getData() {
  const fm = FileManager.local();
  const path = fm.joinPath(fm.cacheDirectory(), "debrief-widget.json");
  try {
    const req = new Request(APP_URL + "data/widget.json?t=" + Date.now());
    req.timeoutInterval = 15;
    const data = await req.loadJSON();
    fm.writeString(path, JSON.stringify(data));
    return data;
  } catch (e) {
    if (fm.fileExists(path)) return JSON.parse(fm.readString(path));
    return null;
  }
}

function timeLabel(iso) {
  const d = new Date(iso);
  const df = new DateFormatter();
  df.dateFormat = "EEE h:mma";
  return df.string(d).replace("AM", "am").replace("PM", "pm");
}

async function build() {
  const data = await getData();
  const w = new ListWidget();
  w.backgroundColor = C.bg;
  w.url = APP_URL + "?period=1d";
  w.setPadding(14, 16, 12, 16);
  w.refreshAfterDate = new Date(Date.now() + 60 * 60 * 1000);

  const head = w.addStack();
  head.centerAlignContent();
  const title = head.addText("Debrief");
  title.font = new Font("Georgia-Bold", 15);
  title.textColor = C.ink;
  head.addSpacer();
  if (data && data.generated_at) {
    const t = head.addText(timeLabel(data.generated_at));
    t.font = Font.systemFont(10.5);
    t.textColor = C.muted;
  }
  w.addSpacer(8);

  if (!data) {
    const t = w.addText("Can't reach Debrief right now.");
    t.font = Font.systemFont(13); t.textColor = C.muted;
    return w;
  }
  const items = (data.items || []).slice(0, MAX);
  if (!items.length) {
    const t = w.addText("Nothing significant reported in the past day.");
    t.font = new Font("Georgia-Italic", 13); t.textColor = C.muted;
  }
  items.forEach((it, i) => {
    const row = w.addStack();
    row.layoutVertically();
    row.url = it.url;
    const label = row.addText((it.group === it.topic ? it.group : `${it.group} · ${it.topic}`).toUpperCase());
    label.font = Font.boldSystemFont(9);
    label.textColor = C.accent;
    row.addSpacer(1);
    const h = row.addText(it.headline);
    h.font = new Font("Georgia", family === "large" ? 13.5 : 13);
    h.textColor = C.ink;
    h.lineLimit = 2;
    h.minimumScaleFactor = 0.85;
    if (i < items.length - 1) w.addSpacer(family === "large" ? 7 : 6);
  });
  w.addSpacer();
  return w;
}

const widget = await build();
if (config.runsInWidget) Script.setWidget(widget);
else await widget.presentLarge();
Script.complete();
