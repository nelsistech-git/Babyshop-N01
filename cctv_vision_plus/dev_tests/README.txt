Wall page check (needs node and the jsdom package):
  cd dev_tests
  npm init -y && npm install jsdom
  python3 -c "import sys;sys.path.insert(0,'../controllers');import wall_page;open('wall.html','w').write(wall_page.WALL_HTML.replace('__TITLE__','Test TV').replace('__TOKEN__','abc'))"
  node wall_page_check.js
Expected: grid of 4 -> red mark on Lobby shows ONLY Lobby full screen with a banner -> after the hold time the grid is back.
