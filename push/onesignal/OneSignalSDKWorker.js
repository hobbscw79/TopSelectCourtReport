importScripts('https://cdn.onesignal.com/sdks/web/v16/OneSignalSDK.sw.js');
// App-icon badge: count alerts since the app was last opened (the page clears it).
self.addEventListener('push',function(e){e.waitUntil((async function(){var n=1;try{var c=await caches.open('ts-badge');var r=await c.match('/badge-count');n=(r?(parseInt(await r.text(),10)||0):0)+1;await c.put('/badge-count',new Response(String(n)))}catch(x){}try{var nav=self.navigator;if(nav&&nav.setAppBadge)await nav.setAppBadge(n);else if(self.registration&&self.registration.setAppBadge)await self.registration.setAppBadge(n)}catch(x){}})())});
self.addEventListener('install',function(){self.skipWaiting()});self.addEventListener('activate',function(e){e.waitUntil(self.clients.claim())});
