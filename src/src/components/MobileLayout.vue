<template>
  <div class="mobile-layout" :data-mobile-screen="currentScreen">
    <div v-if="isMapScreen" class="mobile-map-container mobile-screen">
      <MapExperience simplified @entry-change="mapEntryVisible = $event" />
    </div>

    <div v-else-if="isFullScreen" class="mobile-full-screen mobile-screen">
      <ProfileView v-if="currentScreen === 'profile'" />
      <SubmitView v-else-if="currentScreen === 'submit'" />
      <ContributionsView v-else-if="currentScreen === 'contributions'" />
    </div>

    <div v-else class="mobile-route-screen mobile-screen">
      <header class="mobile-route-header">
        <div class="mobile-route-heading">
          <span class="mobile-route-eyebrow">Active city</span>
          <strong class="mobile-route-title">{{ routeTitle }}</strong>
        </div>
        <CitySelector />
      </header>
      <div class="mobile-route-body">
        <SummaryView v-if="isSummaryScreen" />
        <SpeciesView v-else-if="isSpeciesScreen" />
        <InfoView v-else />
      </div>
    </div>

    <div class="mobile-bottom-bar" :class="{ 'mobile-bottom-bar--overlay-open': !!activeOverlay }">
      <div v-if="!isMapScreen || !mapEntryVisible" class="mobile-bottom-bar-actions">
        <button
          v-for="action in visibleActions"
          :key="action.key"
          class="floating-action mobile-action-btn"
          :class="{
            'mobile-action-btn--active': action.key !== 'submit' && activeOverlay === action.key,
            'mobile-action-btn--icon': action.key === 'submit',
          }"
          :aria-label="action.ariaLabel"
          :aria-pressed="action.key !== 'submit' ? activeOverlay === action.key : undefined"
          :data-testid="`mobile-action-${action.key}`"
          @click="action.onClick"
        >
          <svg v-if="action.key === 'submit'" class="mobile-action-btn__plus" viewBox="-12 -12 24 24" aria-hidden="true">
            <path d="M0 -8V8M-8 0H8" />
          </svg>
          <template v-else>{{ action.label }}</template>
        </button>
      </div>

      <div class="mobile-nav-wrap">
        <transition name="mobile-fade">
          <div v-if="navMenuOpen" class="mobile-nav-menu" aria-label="Mobile navigation">
            <button
              v-for="item in navItems"
              :key="item.screen"
              class="mobile-nav-item"
              :class="{ 'mobile-nav-item--active': currentScreen === item.screen }"
              @click="goToScreen(item.screen)"
            >
              <span class="mobile-nav-item-label">{{ item.label }}</span>
              <span class="mobile-nav-item-copy">{{ item.copy }}</span>
            </button>
            <ThemeSelector class="mobile-theme-selector" />
          </div>
        </transition>
        <button
          class="floating-action mobile-nav-trigger"
          :class="{ 'mobile-nav-trigger--open': navMenuOpen }"
          aria-label="Open navigation menu"
          :aria-expanded="navMenuOpen"
          data-testid="mobile-nav-trigger"
          @click="navMenuOpen = !navMenuOpen"
        >
          <span></span>
          <span></span>
          <span></span>
        </button>
      </div>
    </div>

    <transition name="mobile-slide">
      <div v-if="activeOverlay === 'landmarks'" class="mobile-overlay">
        <div class="mobile-overlay-header">
          <span class="mobile-overlay-title">Search Landmarks</span>
          <button
            class="mobile-overlay-close"
            aria-label="Close overlay"
            data-testid="overlay-close"
            @click="activeOverlay = null"
          >×</button>
        </div>
        <div class="mobile-overlay-body">
          <input
            v-model="search"
            type="text"
            class="mobile-search-input"
            placeholder="Search landmarks..."
          />
          <div class="mobile-landmarks-list">
            <button
              v-for="lm in filtered"
              :key="lm.name"
              class="mobile-landmark-item"
              @click="handleLandmarkClick(lm)"
            >
              {{ lm.name }}
            </button>
            <div v-if="!landmarkLoading && filtered.length === 0" class="mobile-landmarks-empty">
              No landmarks found
            </div>
          </div>
        </div>
      </div>
    </transition>

    <transition name="mobile-slide">
      <div v-if="activeOverlay === 'chat'" class="mobile-overlay mobile-chat-overlay">
        <div class="mobile-overlay-header">
          <span class="mobile-overlay-title">Assistant</span>
          <button
            class="mobile-overlay-close"
            aria-label="Close overlay"
            data-testid="overlay-close"
            @click="activeOverlay = null"
          >×</button>
        </div>
        <ChatPanel />
      </div>
    </transition>
  </div>
</template>

<script setup lang="ts">
import ThemeSelector from './ThemeSelector.vue'
import { computed, defineAsyncComponent, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import MapExperience from './MapExperience.vue'
import CitySelector from './CitySelector.vue'
import { useMapScope } from '../composables/useMapScope'
// The map is the entry; everything else arrives when first shown, so the
// phone's first load carries neither the chat's LLM client nor the
// dashboards' chart and editor code. See docs/MOBILE_LOAD_BUDGET.md.
const ChatPanel = defineAsyncComponent(() => import('./ChatPanel.vue'))
const SummaryView = defineAsyncComponent(() => import('../views/SummaryView.vue'))
const SpeciesView = defineAsyncComponent(() => import('../views/SpeciesView.vue'))
const InfoView = defineAsyncComponent(() => import('../views/InfoView.vue'))
const ProfileView = defineAsyncComponent(() => import('../views/ProfileView.vue'))
const SubmitView = defineAsyncComponent(() => import('../views/SubmitView.vue'))
const ContributionsView = defineAsyncComponent(() => import('../views/ContributionsView.vue'))
import { useLandmarkData } from '../composables/useLandmarkData'
import { useFlyTo } from '../composables/useFlyTo'
import { firebaseAvailable } from '../lib/firebase'
import type { Landmark } from '../types'

type MobileOverlay = 'landmarks' | 'chat' | null
type MobileScreen = 'map' | 'summary' | 'species' | 'info' | 'profile' | 'submit' | 'contributions'
type MobileAction = {
  key: 'landmarks' | 'chat' | 'submit'
  label: string
  ariaLabel: string
  onClick: () => void
}

const route = useRoute()
const router = useRouter()
const { activeCountry, scopeQuery } = useMapScope()
const { landmarks, loading: landmarkLoading } = useLandmarkData()
const { flyTo } = useFlyTo()

const activeOverlay = ref<MobileOverlay>(null)
const mapEntryVisible = ref(true)
watch(mapEntryVisible, visible => {
  if (visible) activeOverlay.value = null
})
const navMenuOpen = ref(false)
const search = ref('')

const currentScreen = computed<MobileScreen>(() => {
  if (route.name === 'summary') return 'summary'
  if (route.name === 'species') return 'species'
  if (route.name === 'info') return 'info'
  if (route.name === 'profile') return 'profile'
  if (route.name === 'submit') return 'submit'
  if (route.name === 'contributions') return 'contributions'
  return 'map'
})

const isMapScreen = computed(() => currentScreen.value === 'map')
const isSummaryScreen = computed(() => currentScreen.value === 'summary')
const isSpeciesScreen = computed(() => currentScreen.value === 'species')
const isFullScreen = computed(
  () =>
    currentScreen.value === 'profile' ||
    currentScreen.value === 'submit' ||
    currentScreen.value === 'contributions',
)

const routeTitle = computed(() => {
  if (isSummaryScreen.value) return activeCountry.value ? 'Country Summary' : 'City Summary'
  if (isSpeciesScreen.value) return 'Species Explorer'
  return 'Project Info'
})

const navItems = computed<Array<{ screen: MobileScreen; label: string; copy: string }>>(() => {
  const items: Array<{ screen: MobileScreen; label: string; copy: string }> = [
    { screen: 'map', label: 'Map', copy: 'Explore trees and landmarks' },
    { screen: 'summary', label: 'Analytics', copy: activeCountry.value ? 'Inspect country summary charts' : 'Inspect city summary charts' },
    { screen: 'species', label: 'Species', copy: 'Browse taxa, traits, and filters' },
    { screen: 'info', label: 'Info', copy: 'Read sources and project notes' },
  ]
  if (firebaseAvailable) {
    items.push(
      { screen: 'contributions', label: 'My contributions', copy: 'Photos and check-ins you submitted' },
      { screen: 'profile', label: 'Profile', copy: 'Sign in, privacy, and data use' },
    )
  }
  return items
})

const visibleActions = computed<MobileAction[]>(() => {
  const actions: MobileAction[] = []
  actions.push({
    key: 'chat',
    label: 'Chat',
    ariaLabel: isSummaryScreen.value
      ? 'Open analytics chat'
      : isSpeciesScreen.value
        ? 'Open species chat'
        : isMapScreen.value
          ? 'Open tree assistant'
          : 'Open project chat',
    onClick: () => openOverlay('chat'),
  })
  if (isMapScreen.value) {
    actions.push({
      key: 'landmarks',
      label: 'Landmarks',
      ariaLabel: 'Open landmarks search',
      onClick: () => openOverlay('landmarks'),
    })
    if (firebaseAvailable) {
      actions.push({
        key: 'submit',
        label: 'Submit a tree',
        ariaLabel: 'Submit a tree',
        onClick: () => {
          navMenuOpen.value = false
          activeOverlay.value = null
          void router.push({ name: 'submit' })
        },
      })
    }
  }
  return actions
})

const filtered = computed(() => {
  const q = search.value.toLowerCase().trim()
  if (!q) return landmarks.value
  return landmarks.value.filter((l) => l.name.toLowerCase().includes(q))
})

watch(
  () => route.name,
  () => {
    // The chat follows the screen rather than closing with it: its
    // conversation lives for the session (useChat keeps it at module level,
    // as the desktop sidebar relies on), and its suggestions and tools
    // already track the route. The landmarks overlay belongs to the map.
    if (activeOverlay.value !== 'chat') activeOverlay.value = null
    navMenuOpen.value = false
  },
)

function openOverlay(overlay: Exclude<MobileOverlay, null>) {
  navMenuOpen.value = false
  activeOverlay.value = activeOverlay.value === overlay ? null : overlay
}

function withoutCountry(query: typeof route.query) {
  const rest = { ...query }
  delete rest.country
  return rest
}

function goToScreen(screen: MobileScreen) {
  navMenuOpen.value = false
  if (currentScreen.value === screen) {
    return
  }
  void router.push({
    name: screen,
    // scopeQuery carries displayCity, so a screen change mid city-switch follows
    // the destination city, and the country when one is the scope.
    query: { ...withoutCountry(route.query), ...scopeQuery.value },
  })
}

function handleLandmarkClick(lm: Landmark) {
  flyTo({ lng: lm.lng, lat: lm.lat, zoom: 16, label: lm.name })
  activeOverlay.value = null
}
</script>

<style scoped>
.mobile-theme-selector { margin: 8px; }
.mobile-layout {
  display: flex;
  flex-direction: column;
  height: 100%;
  width: 100%;
  position: relative;
}

.mobile-screen {
  min-height: 0;
}

.mobile-map-container {
  flex: 1;
  position: relative;
  overflow: hidden;
}

.mobile-full-screen {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding-bottom: 82px;
  background:
    radial-gradient(circle at top left, rgba(var(--accent-rgb), 0.16), transparent 44%),
    linear-gradient(180deg, rgba(var(--surface-rgb), 0.98), rgba(var(--surface-rgb), 0.98));
}

.mobile-route-screen {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  padding-bottom: 82px;
  box-sizing: border-box;
  background:
    radial-gradient(circle at top left, rgba(var(--accent-rgb), 0.16), transparent 44%),
    linear-gradient(180deg, rgba(var(--surface-rgb), 0.98), rgba(var(--surface-rgb), 0.98));
}

.mobile-route-header {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 18px 18px 14px;
  border-bottom: 1px solid rgba(var(--accent-rgb), 0.08);
  background:
    linear-gradient(180deg, rgba(var(--surface-raised-rgb), 0.22), rgba(var(--surface-rgb), 0.88));
}

.mobile-route-heading {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.mobile-route-eyebrow {
  font-size: 0.68rem;
  font-weight: 700;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--color-moss);
}

.mobile-route-title {
  font-family: var(--font-display);
  font-size: 1rem;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  color: var(--color-ink);
}

.mobile-route-body {
  flex: 1;
  min-height: 0;
  overflow: hidden;
}

.mobile-route-body :deep(.summary-page),
.mobile-route-body :deep(.species-page),
.mobile-route-body :deep(.info-page) {
  height: 100%;
}

.mobile-bottom-bar {
  position: absolute;
  left: 14px;
  right: 14px;
  bottom: calc(16px + env(safe-area-inset-bottom, 0px));
  z-index: 30;
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  pointer-events: none;
}

.mobile-bottom-bar--overlay-open {
  z-index: 120;
}

.mobile-bottom-bar-actions {
  display: flex;
  flex: 1 1 auto;
  gap: 10px;
  min-width: 0;
}

.mobile-action-btn {
  gap: 8px;
  padding: 0 14px;
  font-size: 0.78rem;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  pointer-events: auto;
  flex: 1 1 0;
}

.mobile-action-btn:active {
  background: rgba(var(--accent-rgb), 0.24);
  color: var(--color-leaf);
}

.mobile-action-btn--active {
  border-color: rgba(var(--accent-rgb), 0.26);
  background:
    var(--accent-soft);
  color: var(--color-ink);
}

.mobile-action-btn--icon {
  flex: 0 0 46px;
  min-width: 46px;
  padding: 0;
  border-color: var(--color-leaf);
  background: var(--color-leaf);
  color: var(--color-on-accent);
}

.mobile-action-btn--icon:active {
  background: var(--color-leaf);
  color: var(--color-on-accent);
  filter: brightness(0.9);
}

/* Drawn, not typed: a "+" glyph sits wherever its font's metrics put it. */
.mobile-action-btn__plus {
  display: block;
  width: 22px;
  height: 22px;
  fill: none;
  stroke: currentColor;
  stroke-width: 2.4;
  stroke-linecap: round;
}

.mobile-nav-wrap {
  position: relative;
  flex: 0 0 76px;
  width: 76px;
  pointer-events: auto;
}

.mobile-nav-menu {
  max-height: calc(100dvh - 96px);
  overflow-y: auto;
  border-radius: 16px;
  position: fixed;
  left: 14px;
  right: 14px;
  bottom: calc(72px + env(safe-area-inset-bottom, 0px));
  width: auto;
  max-width: none;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px;
  border: 1px solid rgba(var(--accent-rgb), 0.1);
  background:
    var(--surface-1);
  box-shadow: 0 18px 38px rgba(6, 8, 10, 0.38);
  pointer-events: auto;
}

.mobile-nav-item {
  flex-shrink: 0;
  border-radius: 10px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 12px 14px;
  border: 1px solid rgba(var(--accent-rgb), 0.06);
  background: rgba(var(--surface-rgb), 0.56);
  color: rgba(var(--ink-rgb), 0.84);
  text-align: left;
}

.mobile-nav-item--active {
  border-color: rgba(var(--accent-rgb), 0.22);
  background: rgba(var(--accent-rgb), 0.18);
}

.mobile-nav-item-label {
  font-size: 0.8rem;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.mobile-nav-item-copy {
  font-size: 0.74rem;
  line-height: 1.4;
  color: rgba(var(--muted-rgb), 0.82);
}

.mobile-nav-trigger {
  width: 100%;
  min-height: 50px;
  flex-direction: column;
  padding: 10px;
  gap: 5px;
  pointer-events: auto;
}

.mobile-nav-trigger--open {
  border-color: rgba(var(--accent-rgb), 0.26);
  background:
    var(--accent-soft);
}

.mobile-nav-trigger span {
  width: 22px;
  height: 2px;
  border-radius: 999px;
  background: currentColor;
  transition: transform 0.18s ease, opacity 0.18s ease;
}

.mobile-nav-trigger--open span:nth-child(1) {
  transform: translateY(7px) rotate(45deg);
}

.mobile-nav-trigger--open span:nth-child(2) {
  opacity: 0;
}

.mobile-nav-trigger--open span:nth-child(3) {
  transform: translateY(-7px) rotate(-45deg);
}

/* Overlays */
.mobile-overlay {
  position: fixed;
  top: max(72px, calc(env(safe-area-inset-top, 0px) + 16px));
  left: 14px;
  right: 14px;
  bottom: calc(74px + env(safe-area-inset-bottom, 0px));
  z-index: 100;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid rgba(var(--accent-rgb), 0.1);
  border-radius: 24px;
  box-shadow: 0 24px 48px rgba(6, 8, 10, 0.44);
  background:
    linear-gradient(180deg, rgba(var(--surface-rgb), 0.95), rgba(var(--surface-rgb), 0.97));
}

.mobile-overlay-header {
  display: flex;
  align-items: center;
  padding: 14px 16px;
  background:
    linear-gradient(180deg, rgba(var(--surface-raised-rgb), 0.42), rgba(var(--surface-rgb), 0.96));
  border-bottom: 1px solid rgba(var(--accent-rgb), 0.08);
  min-height: 52px;
}

.mobile-overlay-title {
  font-size: 1rem;
  font-weight: 600;
  color: var(--color-ink);
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.mobile-overlay-close {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  padding: 0;
  border-radius: 50%;
  border: 1px solid rgba(var(--accent-rgb), 0.14);
  background: rgba(var(--surface-rgb), 0.72);
  color: rgba(var(--ink-rgb), 0.82);
  font-size: 1.25rem;
  line-height: 1;
  cursor: pointer;
  transition: background 0.15s, color 0.15s, border-color 0.15s;
}

.mobile-overlay-close:hover,
.mobile-overlay-close:focus-visible {
  background: rgba(var(--accent-rgb), 0.24);
  border-color: rgba(var(--accent-rgb), 0.26);
  color: var(--color-leaf);
  outline: none;
}

.mobile-overlay-close:active {
  background: rgba(var(--accent-rgb), 0.36);
}

/* Search overlay body */
.mobile-overlay-body {
  flex: 1;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.mobile-search-input {
  margin: 12px;
  padding: 10px 14px;
  border: 1px solid rgba(var(--accent-rgb), 0.12);
  border-radius: 8px;
  background: rgba(var(--surface-raised-rgb), 0.72);
  color: var(--color-ink);
  font-size: 1rem;
  outline: none;
  transition: border-color 0.15s;
}

.mobile-search-input:focus {
  border-color: rgba(var(--accent-rgb), 0.3);
}

.mobile-search-input::placeholder {
  color: rgba(var(--muted-rgb), 0.7);
}

.mobile-landmarks-list {
  flex: 1;
  overflow-y: auto;
  -webkit-overflow-scrolling: touch;
}

.mobile-landmark-item {
  display: block;
  width: 100%;
  text-align: left;
  padding: 14px 16px;
  border: none;
  background: none;
  color: rgba(var(--ink-rgb), 0.78);
  font-size: 0.95rem;
  cursor: pointer;
  transition: background 0.12s, color 0.12s;
  border-bottom: 1px solid rgba(var(--accent-rgb), 0.08);
}

.mobile-landmark-item:active {
  background: rgba(var(--accent-rgb), 0.18);
  color: var(--color-leaf);
}

.mobile-landmarks-empty {
  padding: 24px 16px;
  font-size: 0.9rem;
  color: rgba(var(--muted-rgb), 0.74);
  font-style: italic;
  text-align: center;
}

/* Info overlay body */
.mobile-info-body {
  overflow-y: auto;
  -webkit-overflow-scrolling: touch;
}

/* Slide transition */
.mobile-fade-enter-active,
.mobile-fade-leave-active {
  transition: opacity 0.18s ease, transform 0.18s ease;
}

.mobile-fade-enter-from,
.mobile-fade-leave-to {
  opacity: 0;
  transform: translateY(8px);
}

.mobile-slide-enter-active,
.mobile-slide-leave-active {
  transition: opacity 0.24s ease, transform 0.3s ease;
}

.mobile-slide-enter-from,
.mobile-slide-leave-to {
  opacity: 0;
  transform: translateY(100%);
}
</style>

<!-- Non-scoped overrides for embedded ChatPanel -->
<style>
.mobile-chat-overlay .chat-panel {
  width: 100% !important;
  min-width: 0 !important;
  border-left: none !important;
  flex: 1;
  height: auto !important;
  min-height: 0;
  overflow: hidden;
  border-radius: 0 0 24px 24px;
}

.mobile-chat-overlay .chat-header {
  display: none;
}

.mobile-chat-overlay .chat-panel {
  background:
    linear-gradient(180deg, rgba(var(--surface-rgb), 0.98), rgba(var(--surface-rgb), 0.98));
}
</style>
