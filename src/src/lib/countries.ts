import { CITY_CONFIG, closestCityTo, type CityCode } from '../composables/useMapData'

/**
 * Countries, as the map and the summary page group cities into them.
 *
 * A city's country is its code's ISO 3166 prefix (`USBOS` is `US`), the same
 * rule `country` follows in data/raw/core.preql, so a new city needs no list
 * edited here.
 */
export type CountryCode = string

/** Below this zoom the map is looking at a country, not a city. */
export const COUNTRY_ZOOM = 7

export function countryOf(city: CityCode): CountryCode {
  return city.slice(0, 2).toUpperCase()
}

const regionNames = new Intl.DisplayNames(['en'], { type: 'region' })

export function countryName(country: CountryCode): string {
  try {
    return regionNames.of(country) ?? country
  } catch {
    return country
  }
}

/** Every country with at least one city, and its cities. */
export const COUNTRY_CITIES: Record<CountryCode, CityCode[]> = (() => {
  const out: Record<CountryCode, CityCode[]> = {}
  for (const city of Object.keys(CITY_CONFIG)) (out[countryOf(city)] ??= []).push(city)
  return out
})()

export function isCountry(value: unknown): value is CountryCode {
  return typeof value === 'string' && value in COUNTRY_CITIES
}

/** A route query value as a country, or null. */
export function readRouteCountry(value: unknown): CountryCode | null {
  const country = Array.isArray(value) ? value[0] : value
  return isCountry(country) ? country : null
}

/** The country of the city nearest a point: what a zoomed-out camera is looking at. */
export function countryAt(lat: number, lng: number): CountryCode {
  return countryOf(closestCityTo(lat, lng))
}

/**
 * Where the map flies to show a country: the middle of its cities' box, at a
 * zoom that fits the box, kept under COUNTRY_ZOOM so the camera lands in
 * country scope.
 */
export function countryView(country: CountryCode): { lat: number; lng: number; zoom: number } | null {
  const cities = COUNTRY_CITIES[country]
  if (!cities?.length) return null
  let minLng = Infinity, maxLng = -Infinity, minLat = Infinity, maxLat = -Infinity
  for (const city of cities) {
    const [lng, lat] = CITY_CONFIG[city].center
    minLng = Math.min(minLng, lng); maxLng = Math.max(maxLng, lng)
    minLat = Math.min(minLat, lat); maxLat = Math.max(maxLat, lat)
  }
  const lat = (minLat + maxLat) / 2
  const lng = (minLng + maxLng) / 2
  // A web-mercator tile is 360° wide at z0; leave a third again for margin.
  const span = Math.max(maxLng - minLng, (maxLat - minLat) / Math.cos((lat * Math.PI) / 180), 1) * 1.6
  const zoom = Math.min(COUNTRY_ZOOM - 1, Math.max(2, Math.log2(360 / span)))
  return { lat, lng, zoom }
}
