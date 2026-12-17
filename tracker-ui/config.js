/* Optional integrations. All OFF by default: the tracker works fully on its own.
   To plug in your own auto-tracker or assistant, set the URLs below (same origin, or one that
   allows CORS with credentials). See README.md, "Optional integrations", for the JSON shapes. */
window.TRACKER_INTEGRATIONS = Object.assign({
  pendingUrl: null,     // e.g. '/assistant/api/tracking/pending': proposed sessions for the Review page
  liveUrl: null,        // e.g. '/assistant/api/tracking/live': live auto-tracked time on Today
  activityScript: null  // e.g. '/assistant/activity.js': extra script loaded on every page
}, window.TRACKER_INTEGRATIONS || {});
