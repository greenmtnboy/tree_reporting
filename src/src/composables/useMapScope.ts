import { computed, ref } from 'vue'
import { useMapData } from './useMapData'
import { countryName, type CountryCode } from '../lib/countries'

/**
 * Whether the app is looking at a city or a whole country.
 *
 * The bookmark city (useMapData's `displayCity`) follows the camera while it is
 * close enough to look at a place. Zoomed out past COUNTRY_ZOOM the map sets
 * `activeCountry` to the country under the camera, and the selector, the
 * sidebar's summary link and the summary page follow it; picking a country in
 * the selector sets it too. Null is city scope.
 */
const activeCountry = ref<CountryCode | null>(null)
/** A country someone picked, for the map to fly out to the next time it is on screen. */
const pendingCountryView = ref<CountryCode | null>(null)

export function useMapScope() {
  const { displayCity } = useMapData()

  /** What the selector and titles name: the country, or the bookmark city. */
  const scopeLabel = computed(() => (activeCountry.value ? countryName(activeCountry.value) : null))

  /** The query a link to another tab carries: the city always, the country when one is active. */
  const scopeQuery = computed(() => ({
    city: displayCity.value,
    ...(activeCountry.value ? { country: activeCountry.value } : {}),
  }))

  function setActiveCountry(country: CountryCode | null) {
    if (activeCountry.value !== country) activeCountry.value = country
  }

  /** Pick a country: it becomes the scope now, and the map flies out to it when it is next shown. */
  function chooseCountry(country: CountryCode) {
    setActiveCountry(country)
    pendingCountryView.value = country
  }

  return { activeCountry, pendingCountryView, scopeLabel, scopeQuery, setActiveCountry, chooseCountry }
}
