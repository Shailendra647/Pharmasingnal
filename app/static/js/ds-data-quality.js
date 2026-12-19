(function () {
  var loading = document.getElementById("dq-loading");
  if (!loading) return;
  var poll = function () {
    fetch("/api/data-quality", { credentials: "same-origin" })
      .then(function (r) {
        return r.json().then(function (j) { return { status: r.status, body: j }; });
      })
      .then(function (x) {
        if (x.status === 200 && x.body && x.body.audit) {
          window.location.reload();
        } else {
          setTimeout(poll, 1500);
        }
      })
      .catch(function () { setTimeout(poll, 2000); });
  };
  setTimeout(poll, 1500);
})();
