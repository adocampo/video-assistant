import { ref, shallowRef } from 'vue'

// Optional toolbar action: { icon, title, onClick }
// The view that needs it registers it on mount and clears it on unmount.
// shallowRef: with a normal ref() the object gets wrapped in a reactive proxy
// and `toolbarAction.value === myObject` would never be true — the cleanup
// guards of the "only clear if it's still mine" style would never work.
export const toolbarAction = shallowRef(null)

// Toolbar three-dot menu: { items: [{ icon, label, onClick, checked }] }
// An item can have `children: [...]` → rendered as a submenu (like MA's
// "Filter by genre" / "Sort options").
export const toolbarMenu = shallowRef(null)

// Dynamic toolbar subtitle (e.g. the explorer's breadcrumb)
export const toolbarCrumb = ref('')

// Toolbar title and icon a view can hijack (guide, TMDB detail…). No longer
// needed for routes with libId (/movie/…, /series/…): the shell resolves the
// library's CATEGORY (Series/Movies) from the libraries cache and shows it
// from the first frame. Empty = whatever the route or its library says.
export const toolbarTitle = ref('')
export const toolbarIcon = ref('')

// Navigable toolbar breadcrumb: [{ title, to }]. When a view fills it, it
// replaces the simple subtitle: each segment with `to` is clickable
// (Series → Name → Season). The view sets it on load and clears it on leave.
// shallowRef, like toolbarAction: with ref() the array gets wrapped in a proxy
// and the cleanup guard "only clear if crumbs.value is still MY array" would
// never hold — the crumb would be orphaned on the next view.
export const crumbs = shallowRef([])
