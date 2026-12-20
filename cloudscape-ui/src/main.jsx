import React from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';
import { initColorMode } from './utils/theme';

// Light or dark before the first paint, so the page does not flash.
initColorMode();

// Render the app
ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);
