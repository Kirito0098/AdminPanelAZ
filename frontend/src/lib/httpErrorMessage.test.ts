import { describe, expect, it } from 'vitest'
import { parseHttpErrorBody } from '@/lib/httpErrorMessage'

describe('parseHttpErrorBody', () => {
  it('turns a FastAPI 422 detail array into Russian text', () => {
    const body = JSON.stringify({
      detail: [
        {
          type: 'greater_than_equal',
          loc: ['query', 'days'],
          msg: 'Input should be greater than or equal to 1',
          input: 0,
        },
      ],
    })

    const message = parseHttpErrorBody(body, 422)

    expect(message).not.toContain('[{')
    expect(message).toContain('days')
  })

  it('keeps a plain string detail untouched', () => {
    expect(parseHttpErrorBody(JSON.stringify({ detail: 'Пользователь не найден' }), 400)).toBe(
      'Пользователь не найден',
    )
  })

  it('keeps a detail message object untouched', () => {
    expect(
      parseHttpErrorBody(JSON.stringify({ detail: { message: 'Синхронизация уже выполняется' } }), 409),
    ).toBe('Синхронизация уже выполняется')
  })

  it('extracts preflight errors from a 422 detail object', () => {
    const body = JSON.stringify({
      detail: {
        errors: [
          'Replica «replica-11» не online',
          'Primary «primary-10» не online',
        ],
      },
    })

    const message = parseHttpErrorBody(body, 422)

    expect(message).toContain('Replica «replica-11» не online')
    expect(message).not.toContain('{')
  })

  it('does not print a JSON object for a code-only detail', () => {
    const message = parseHttpErrorBody(
      JSON.stringify({ detail: { code: 'active_node_changed' } }),
      409,
    )

    expect(message).not.toContain('{')
    expect(message).toContain('409')
  })

  it.each([
    ['Value error, Пароль слишком короткий', true],
    ['String should have at least 8 characters', false],
  ])('shows a validation message only when it is Russian: %s', (msg, shown) => {
    const message = parseHttpErrorBody(JSON.stringify({ detail: [{ loc: ['body', 'password'], msg }] }), 422)

    expect(message.includes(msg.replace('Value error, ', ''))).toBe(shown)
  })

  it('maps an HTML 502 body to the status message', () => {
    const message = parseHttpErrorBody('<html><head><title>502 Bad Gateway</title></head></html>', 502)

    expect(message).toContain('502')
    expect(message).not.toContain('<html')
  })
})
