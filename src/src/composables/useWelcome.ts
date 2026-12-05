import { ref } from 'vue'

// The welcome popup opens on its own once, on the first visit, and the map's
// Controls button opens it again on demand. One module-level ref so both reach
// the same dialog.
export const WELCOME_STORAGE_KEY = 'sf_trees_welcome_dismissed'

const welcomeOpen = ref(false)
// A phone's map route opens on the Near Me / Explore City screen; the welcome
// waits until a choice has been made and MapExperience says its map is
// showing. False until it says so: unknown means hidden, so the dialog never
// flashes over the entry screen (and steals its focus) while it mounts.
const phoneMapShowing = ref(false)

export function setPhoneMapShowing(showing: boolean) {
  phoneMapShowing.value = showing
}

function readDismissed(): boolean {
  try {
    return localStorage.getItem(WELCOME_STORAGE_KEY) !== null
  } catch {
    return false
  }
}

export function useWelcome() {
  /** Open it if this browser has never dismissed it. */
  function showOnFirstVisit() {
    if (!readDismissed()) welcomeOpen.value = true
  }

  function openWelcome() {
    welcomeOpen.value = true
  }

  function closeWelcome(remember: boolean) {
    welcomeOpen.value = false
    if (!remember) return
    try {
      localStorage.setItem(WELCOME_STORAGE_KEY, '1')
    } catch {
      // Private mode or storage disabled: it will open again next visit.
    }
  }

  return { welcomeOpen, phoneMapShowing, showOnFirstVisit, openWelcome, closeWelcome }
}
