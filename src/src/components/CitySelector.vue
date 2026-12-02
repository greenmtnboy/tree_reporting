<template>
  <select
    class="city-select"
    :value="selectedValue"
    aria-label="Select city or country"
    data-testid="city-select"
    @change="handleChange"
  >
    <optgroup label="Countries">
      <option v-for="{ code, label } in sortedCountries" :key="code" :value="`${COUNTRY_PREFIX}${code}`">
        {{ label }}
      </option>
    </optgroup>
    <optgroup label="Cities">
      <option v-for="{ code, label } in sortedCities" :key="code" :value="code">
        {{ label }}
      </option>
    </optgroup>
  </select>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useMapData, CITY_CONFIG, type CityCode } from '../composables/useMapData'
import { useMapLifecycle } from '../composables/useMapLifecycle'
import { cityOptionLabels } from './cityOptionLabels'
import { useMapScope } from '../composables/useMapScope'
import { useFlyTo } from '../composables/useFlyTo'
import { COUNTRY_CITIES, countryName } from '../lib/countries'

/** Country options' values, which no city code starts with. */
const COUNTRY_PREFIX = 'country:'

const router = useRouter()
const route = useRoute()
const { displayCity, markInitialUserCityDetectionDone } = useMapData()
const { activateCity } = useMapLifecycle()
const { activeCountry, chooseCountry, setActiveCountry } = useMapScope()
const { flyTo } = useFlyTo()

const selectedValue = computed(() => (activeCountry.value ? `${COUNTRY_PREFIX}${activeCountry.value}` : displayCity.value))

const sortedCountries = computed(() =>
  Object.entries(COUNTRY_CITIES)
    .map(([code, cities]) => ({ code, label: `${countryName(code)} (${cities.length} ${cities.length === 1 ? 'city' : 'cities'})` }))
    .sort((a, b) => a.label.localeCompare(b.label)),
)

const sortedCities = computed(() => {
  const labels = cityOptionLabels(CITY_CONFIG)
  return Object.keys(CITY_CONFIG)
    .map((code) => ({ code, label: labels[code] }))
    .sort((a, b) => a.label.localeCompare(b.label))
})

function handleChange(e: Event) {
  const select = e.target as HTMLSelectElement
  const value = select.value
  // A manual pick settles the initial-city question — IP/geolocation detection
  // still in flight must not override it.
  markInitialUserCityDetectionDone()
  // Hand the keyboard and wheel back to the map: a select that keeps focus
  // turns the next arrow key or scroll into another city switch.
  select.blur()
  const canvas = document.querySelector<HTMLElement>('.tree-map .maplibregl-canvas')
  canvas?.focus({ preventScroll: true })
  if (value.startsWith(COUNTRY_PREFIX)) {
    // A country: the scope now, and the map flies out to it (now, or when next shown).
    const country = value.slice(COUNTRY_PREFIX.length)
    chooseCountry(country)
    if (route.name !== 'map') void router.replace({ query: { ...route.query, country } })
    return
  }
  const city = value as CityCode
  const leavingCountry = activeCountry.value !== null
  setActiveCountry(null)
  if (route.name !== 'map') {
    activateCity(city)
  } else if (leavingCountry && city === displayCity.value) {
    // Already the bookmark, so the route will not move the camera: fly back in to it.
    const [lng, lat] = CITY_CONFIG[city].center
    flyTo({ lng, lat, zoom: 13 })
  }
  const query = { ...route.query }
  delete query.country
  void router.replace({ query: { ...query, city, ...(route.name === 'map' ? { mode: 'explore' } : {}) } })
}
</script>

<style scoped>
.city-select {
  width: auto; min-width: 196px; flex: 1 1 0; padding: 10px 14px;
  border: 1px solid var(--color-border); border-radius: 9px; background: var(--surface-1);
  color: var(--color-ink); font-size: .84rem; font-weight: 500; cursor: pointer;
  transition: border-color .15s;
}
.city-select:hover, .city-select:focus { border-color: var(--color-leaf); }
.city-select option { background: var(--surface-1); color: var(--color-ink); }
</style>
