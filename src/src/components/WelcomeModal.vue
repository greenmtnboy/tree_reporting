<template>
  <Teleport to="body">
    <transition name="modal-fade">
      <div v-if="shown" class="welcome-overlay" data-testid="welcome-modal" @click.self="dismiss">
        <div class="welcome-modal" role="dialog" aria-modal="true" aria-labelledby="welcome-title">
          <div class="welcome-header">
            <h2 id="welcome-title">Welcome to Tree Explorer</h2>
            <button ref="closeBtn" class="welcome-close" @click="dismiss" aria-label="Close">&times;</button>
          </div>
          <div class="welcome-body">
            <p>
              Tree Explorer is an interactive map of <strong>individual trees</strong> across many cities.
              Wander your favourite city to discover the diversity and distribution of its urban forest.
            </p>

            <div class="welcome-section welcome-controls" data-testid="welcome-controls">
              <h3>Map controls</h3>
              <dl v-if="!isMobile" class="controls-list">
                <dt><kbd>W</kbd><kbd>A</kbd><kbd>S</kbd><kbd>D</kbd> or arrow keys</dt>
                <dd>Move around the map</dd>
                <dt>Left-drag</dt>
                <dd>Pan</dd>
                <dt>Right-drag <span class="controls-or">or</span> <kbd>Ctrl</kbd> + drag</dt>
                <dd>Rotate and tilt the view</dd>
                <dt>Scroll wheel <span class="controls-or">or</span> <kbd>+</kbd> <kbd>&minus;</kbd></dt>
                <dd>Zoom in and out</dd>
                <dt><kbd>Shift</kbd> + arrow keys</dt>
                <dd>Rotate and tilt from the keyboard</dd>
                <dt>Double-click</dt>
                <dd>Zoom in on a spot</dd>
                <dt>Click a tree</dt>
                <dd>Open its details card</dd>
                <dt>Compass letters</dt>
                <dd>Turn to face north, east, south or west</dd>
              </dl>
              <dl v-else class="controls-list">
                <dt>Drag</dt>
                <dd>Pan</dd>
                <dt>Pinch</dt>
                <dd>Zoom in and out</dd>
                <dt>Tap a tree</dt>
                <dd>Open its details card</dd>
              </dl>
              <p v-if="!isMobile" class="controls-hint">
                Reopen this any time with the <strong>Controls</strong> button at the bottom left of the map.
              </p>
            </div>

            <p>
              You can explore freely, or ask the <strong>AI agent assistant</strong> in the chat panel
              questions, request filters, or let it guide you through interesting patterns in the data.
            </p>
            <p>
              Tree and city level summary reports, on the left, give you a quick overview.
              You can also navigate by landmark in most cities: a great way to explore the trees
              around your favourite parks, buildings, monuments and other points of interest.
            </p>
            <div class="welcome-section">
              <h3>Agent API Access</h3>
              <p>
                You can <strong>bring your own API token</strong> for unlimited use, or try a limited
                use<strong> demo token</strong>.
              </p>
            </div>

            <div class="welcome-section">
              <h3>Data Sources</h3>
              <p>
                Tree inventories come from each city's open data portal, enriched with species
                metadata and landmarks. See the full list on the
                <router-link to="/info#data-sources" @click="dismiss">data sources page</router-link>.
              </p>
              <p class="welcome-disclaimer">
                Species metadata may contain inaccuracies. Corrections are welcome!
              </p>
            </div>

            <p class="welcome-fun">Have fun exploring!</p>
          </div>
          <div class="welcome-footer">
            <label class="welcome-dismiss-label">
              <input type="checkbox" v-model="dontShowAgain" />
              Don't show this again
            </label>
            <button class="welcome-btn" @click="dismiss">Get Started</button>
          </div>
        </div>
      </div>
    </transition>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, ref, watch, nextTick, onMounted, onUnmounted } from 'vue'
import { useRoute } from 'vue-router'
import { useWelcome } from '../composables/useWelcome'
import { useIsMobile } from '../composables/useIsMobile'

const { welcomeOpen, phoneMapShowing, showOnFirstVisit, closeWelcome } = useWelcome()
const { isMobile } = useIsMobile()
const route = useRoute()

// Nothing until the router has resolved the first route (before then the name
// is not yet 'map'). A phone's map route opens on its own Near Me / Explore
// City screen; the welcome waits behind it and appears once a choice opens the
// map.
const shown = computed(() => {
  if (!welcomeOpen.value || route.matched.length === 0) return false
  if (isMobile.value && route.name === 'map') return phoneMapShowing.value
  return true
})

const dontShowAgain = ref(true)
const closeBtn = ref<HTMLButtonElement | null>(null)
let returnFocus: HTMLElement | null = null

onMounted(() => {
  showOnFirstVisit()
  window.addEventListener('keydown', onKeydown)
})
onUnmounted(() => window.removeEventListener('keydown', onKeydown))

// Take focus while open, so the map's WASD and arrow keys don't move the
// camera behind the dialog, and hand it back on close.
watch(shown, async (open) => {
  if (open) {
    returnFocus = document.activeElement as HTMLElement | null
    await nextTick()
    closeBtn.value?.focus()
  } else {
    returnFocus?.focus?.()
    returnFocus = null
  }
}, { immediate: true })

function onKeydown(e: KeyboardEvent) {
  if (shown.value && e.key === 'Escape') dismiss()
}

function dismiss() {
  closeWelcome(dontShowAgain.value)
}
</script>

<style scoped>
.welcome-overlay {
  position: fixed;
  inset: 0;
  background: rgba(6, 10, 14, 0.7);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 1000;
  padding: 16px;
}

.welcome-modal {
  width: 100%;
  max-width: 520px;
  max-height: 90vh;
  overflow-y: auto;
  background:
    linear-gradient(180deg, rgba(var(--surface-rgb), 0.98), rgba(var(--surface-rgb), 0.98));
  border: 1px solid rgba(var(--accent-rgb), 0.18);
  box-shadow: 0 24px 56px rgba(6, 8, 10, 0.55);
  display: flex;
  flex-direction: column;
}

.welcome-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 16px 20px;
  border-bottom: 1px solid rgba(var(--accent-rgb), 0.1);
}

.welcome-header h2 {
  font-family: var(--font-display);
  font-size: 1rem;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--color-ink);
  margin: 0;
}

.welcome-close {
  background: transparent;
  border: 1px solid rgba(var(--accent-rgb), 0.2);
  color: var(--color-ink);
  width: 30px;
  height: 30px;
  font-size: 1rem;
  line-height: 1;
  cursor: pointer;
  transition: background 0.15s, border-color 0.15s;
}

.welcome-close:hover {
  background: rgba(var(--accent-rgb), 0.08);
  border-color: rgba(var(--accent-rgb), 0.4);
}

.welcome-body {
  padding: 16px 20px;
  font-size: 0.9rem;
  line-height: 1.6;
  color: rgba(var(--ink-rgb), 0.82);
}

.welcome-body p {
  margin-bottom: 12px;
}

.welcome-body strong {
  color: var(--color-leaf);
  font-weight: 600;
}

.welcome-section {
  margin: 16px 0;
  padding: 12px 14px;
  background: rgba(var(--accent-rgb), 0.08);
  border: 1px solid rgba(var(--accent-rgb), 0.12);
  border-left: 3px solid var(--color-moss);
}

.welcome-section h3 {
  font-family: var(--font-display);
  font-size: 0.72rem;
  font-weight: 600;
  color: var(--color-leaf);
  margin-bottom: 6px;
  text-transform: uppercase;
  letter-spacing: 0.08em;
}

.welcome-section p {
  margin-bottom: 0;
}

.welcome-section p + p {
  margin-top: 8px;
}

.welcome-section ul {
  list-style: none;
  padding: 0;
  margin: 4px 0 8px;
}

.welcome-section ul li {
  padding: 2px 0;
}

.welcome-section ul li::before {
  content: '• ';
  color: var(--color-moss);
}

.welcome-section a {
  color: var(--color-leaf);
  text-decoration: none;
}

.welcome-section a:hover {
  text-decoration: underline;
}

.controls-list {
  display: grid;
  grid-template-columns: max-content 1fr;
  gap: 6px 14px;
  margin: 2px 0 0;
  font-size: 0.84rem;
}

.controls-list dt {
  color: var(--color-ink);
  white-space: nowrap;
}

.controls-list dd {
  margin: 0;
}

.controls-or {
  color: var(--color-muted);
  font-size: 0.78rem;
}

.welcome-body kbd {
  display: inline-block;
  min-width: 1.6em;
  padding: 0 5px;
  margin-right: 2px;
  font-family: var(--font-display);
  font-size: 0.74rem;
  line-height: 1.6;
  text-align: center;
  color: var(--color-ink);
  background: rgba(var(--surface-rgb), 0.9);
  border: 1px solid rgba(var(--accent-rgb), 0.3);
  border-bottom-width: 2px;
  border-radius: 4px;
}

.welcome-section .controls-hint {
  margin-top: 10px;
  font-size: 0.8rem;
  color: var(--color-muted);
}

.welcome-disclaimer {
  font-size: 0.8rem;
  color: var(--color-muted);
  font-style: italic;
  margin-top: 8px;
}

.welcome-fun {
  font-family: var(--font-display);
  font-size: 0.95rem;
  font-weight: 500;
  letter-spacing: 0.04em;
  color: var(--color-leaf);
  text-align: center;
  margin-top: 16px;
  margin-bottom: 0 !important;
}

.welcome-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 20px;
  border-top: 1px solid rgba(var(--accent-rgb), 0.1);
}

.welcome-dismiss-label {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 0.8rem;
  color: var(--color-muted);
  cursor: pointer;
}

.welcome-dismiss-label input[type="checkbox"] {
  accent-color: var(--color-moss);
}

.welcome-btn {
  border-radius: 8px;
  background: var(--color-leaf);
  color: var(--color-on-accent);
  border: 1px solid rgba(var(--accent-rgb), 0.3);
  padding: 8px 22px;
  font-family: var(--font-display);
  font-size: 0.8rem;
  font-weight: 600;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  cursor: pointer;
  transition: background 0.15s, border-color 0.15s;
}

.welcome-btn:hover {
  background: var(--color-moss);
  border-color: rgba(var(--accent-rgb), 0.5);
}

.modal-fade-enter-active,
.modal-fade-leave-active {
  transition: opacity 0.3s ease;
}

.modal-fade-enter-from,
.modal-fade-leave-to {
  opacity: 0;
}

.modal-fade-enter-active .welcome-modal,
.modal-fade-leave-active .welcome-modal {
  transition: transform 0.3s ease;
}

.modal-fade-enter-from .welcome-modal {
  transform: scale(0.95) translateY(10px);
}

.modal-fade-leave-to .welcome-modal {
  transform: scale(0.95) translateY(10px);
}
</style>
