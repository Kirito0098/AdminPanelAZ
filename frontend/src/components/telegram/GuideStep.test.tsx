// @vitest-environment jsdom
import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import GuideStep from './GuideStep'

describe('GuideStep', () => {
  it('renders as a list item so the guide is announced as an ordered list', () => {
    const { container } = render(
      <ol>
        <GuideStep step={1} title="Первый шаг">
          Текст шага
        </GuideStep>
      </ol>,
    )
    const item = container.querySelector('li')
    expect(item).not.toBeNull()
    expect(item?.textContent).toContain('Первый шаг')
  })
})
