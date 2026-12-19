import { lazy, StrictMode, Suspense } from 'react'
import { createRoot } from 'react-dom/client'
import './styles/tokens.css'
import './styles/global.css'
import App from './App'

const MorningDemo = lazy(() => import('./demo/MorningDemo'))
const demo = new URLSearchParams(location.search).get('demo') === 'morning'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    {demo ? (
      <Suspense fallback={null}>
        <MorningDemo />
      </Suspense>
    ) : (
      <App />
    )}
  </StrictMode>,
)
