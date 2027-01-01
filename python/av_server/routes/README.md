# routes

One file per topic. A route reads the request, does its work with `services/` and answers. A route file never imports
the app or another route file; what two of them share belongs in `services/`. The app includes them in `../app.py`,
and their order there matters.
