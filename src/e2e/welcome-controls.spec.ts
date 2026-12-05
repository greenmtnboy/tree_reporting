import { test, expect } from '@playwright/test'

test.describe('Desktop welcome and map controls', () => {
  test.use({ viewport: { width: 1280, height: 800 } })

  test('the first visit to the map opens the welcome with its controls, and the Controls button reopens it', async ({ page }) => {
    await page.goto('/#/')
    const welcome = page.getByTestId('welcome-modal')
    await expect(welcome).toBeVisible({ timeout: 15_000 })
    const controls = welcome.getByTestId('welcome-controls')
    await expect(controls).toContainText('Move around the map')
    await expect(controls).toContainText('Rotate and tilt the view')

    await welcome.getByRole('button', { name: 'Get Started' }).click()
    await expect(welcome).toHaveCount(0)
    expect(await page.evaluate(() => localStorage.getItem('sf_trees_welcome_dismissed'))).toBe('1')

    await page.getByTestId('map-controls-button').click()
    await expect(welcome).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(welcome).toHaveCount(0)
  })

  test('a dismissed welcome stays closed on the next visit', async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('sf_trees_welcome_dismissed', '1'))
    await page.goto('/#/')
    await expect(page.getByTestId('map-controls-button')).toBeVisible({ timeout: 15_000 })
    await expect(page.getByTestId('welcome-modal')).toHaveCount(0)
  })
})

test.describe('Phone welcome', () => {
  test.use({ viewport: { width: 390, height: 844 } })

  test('the welcome waits behind the Near Me / Explore City screen and opens with the map', async ({ page }) => {
    await page.goto('/#/')
    await expect(page.locator('.map-entry')).toBeVisible()
    await expect(page.getByTestId('welcome-modal')).toHaveCount(0)

    await page.getByRole('button', { name: 'Explore City', exact: true }).click()
    await expect(page.locator('.tree-map')).toBeVisible()
    const welcome = page.getByTestId('welcome-modal')
    await expect(welcome).toBeVisible()
    await expect(welcome.getByTestId('welcome-controls')).toContainText('Pinch')
    await welcome.getByRole('button', { name: 'Get Started' }).click()
    await expect(welcome).toHaveCount(0)
  })
})
