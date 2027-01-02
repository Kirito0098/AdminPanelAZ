import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App'
import { initCspNonce } from './lib/cspNonce'
import { installPreloadErrorReload } from './lib/lazyWithRetry'
import { applyThemeClass, getStoredTheme } from './lib/theme'
import './styles/index.css'
import './styles/relay.css'

initCspNonce()
installPreloadErrorReload()
applyThemeClass(getStoredTheme())

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
)
