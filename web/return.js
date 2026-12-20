// Retain only the local review query across Discord sign-in.
try {
  if (location.pathname === "/review/") sessionStorage.setItem("returnToReview", location.search);
} catch {
  /* Browsers with storage disabled return to the default project. */
}
