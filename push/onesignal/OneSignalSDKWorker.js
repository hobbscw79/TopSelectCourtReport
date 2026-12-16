importScripts('https://cdn.onesignal.com/sdks/web/v16/OneSignalSDK.sw.js');
// App-icon badge: count alerts since the app was last opened (the page clears it).
self.addEventListener('push',function(e){e.waitUntil((async function(){try{var c=await caches.open('ts-badge');var r=await c.match('/badge-count');var n=r?(parseInt(await r.text(),10)||0):0;n++;await c.put('/badge-count',new Response(String(n)));if(self.navigator&&self.navigator.setAppBadge)await self.navigator.setAppBadge(n)}catch(x){}})())});
