import React from 'react'
import ReactDOM from 'react-dom/client'
import Studio from './hub/Studio'
import {dismissSplash} from './splash'
import './site/font/geist.css'

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <Studio />
  </React.StrictMode>,
)
dismissSplash()
