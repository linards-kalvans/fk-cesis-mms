/* Local agreement PDF: start/retry generation over AJAX, then poll the
   permissioned status GET until the worker publishes a ready artifact.

   Presentation only. The forms keep their normal POST fallback and every
   mutation still lands on the registered admin review-action endpoint. The
   script never replays a POST on its own: a failed request stops, shows
   recovery guidance, and waits for staff to click again. */
(function () {
  "use strict";

  var panel = document.querySelector("[data-pdf-panel]");
  if (!panel) { return; }

  var statusUrl = panel.getAttribute("data-pdf-status-url") || "";
  var initialStatus = panel.getAttribute("data-pdf-initial-status") || "";
  var initialReady = panel.getAttribute("data-pdf-initial-ready") === "true";
  var signingAllowed =
    panel.getAttribute("data-pdf-signing-allowed") === "true";
  var hasArtifact = panel.getAttribute("data-pdf-has-artifact") === "true";
  var pollInterval = parseInt(
    panel.getAttribute("data-pdf-poll-interval") || "2000", 10
  );
  var maxAttempts = parseInt(
    panel.getAttribute("data-pdf-max-attempts") || "30", 10
  );

  var spinner = panel.querySelector("[data-pdf-spinner]");
  var errorNote = panel.querySelector("[data-pdf-error]");
  var timeoutNote = panel.querySelector("[data-pdf-timeout]");
  var statusLabel = panel.querySelector("[data-pdf-status-label]");
  var pendingCallout = document.querySelector("[data-pdf-pending-callout]");
  var downloadLink = document.querySelector("[data-pdf-download]");
  var disabledDownload = document.querySelector(
    "[data-pdf-download-disabled]"
  );
  var retryForm = panel.querySelector(
    '[data-pdf-action-form][data-pdf-action="retry_pdf"]'
  );
  var generateForm = panel.querySelector(
    '[data-pdf-action-form][data-pdf-action="generate_pdf"]'
  );
  var signingButtons = document.querySelectorAll("[data-signing-submit]");

  var labels = {
    unrequested: panel.getAttribute("data-pdf-label-unrequested") || "",
    pending: panel.getAttribute("data-pdf-label-pending") || "",
    stale_pending: panel.getAttribute("data-pdf-label-stale-pending") || "",
    ready: panel.getAttribute("data-pdf-label-ready") || "",
    failed: panel.getAttribute("data-pdf-label-failed") || ""
  };
  var timeoutMessage = panel.getAttribute("data-pdf-message-timeout") || "";
  var errorMessage = panel.getAttribute("data-pdf-message-error") || "";

  var attempts = 0;
  var timer = null;
  var stopped = false;
  var posting = false;

  function setHidden(element, hidden) {
    if (!element) { return; }
    element.hidden = hidden;
    if (hidden) {
      element.setAttribute("hidden", "");
    } else {
      element.removeAttribute("hidden");
    }
  }

  function setFormVisible(form, visible) {
    if (!form) { return; }
    setHidden(form, !visible);
  }

  function setButtonsDisabled(form, disabled) {
    if (!form) { return; }
    form.querySelectorAll("button").forEach(function (button) {
      button.disabled = disabled;
    });
  }

  function ensureRetryControl() {
    if (retryForm) { return retryForm; }
    if (!generateForm) { return null; }
    generateForm.setAttribute("data-pdf-action", "retry_pdf");
    var button = generateForm.querySelector('button[value="generate_pdf"]');
    if (button) {
      button.setAttribute("value", "retry_pdf");
      button.textContent = "Mēģināt vēlreiz";
    }
    retryForm = generateForm;
    return retryForm;
  }

  function stopPolling() {
    stopped = true;
    if (timer !== null) {
      window.clearTimeout(timer);
      timer = null;
    }
  }

  function unlockSigning() {
    // The server renders both signing buttons disabled until the local PDF
    // is ready and an artifact is on file. When readiness arrives through
    // polling and the artifact was already uploaded, unlock them in place
    // instead of forcing a reload. A missing billing plan keeps them locked.
    if (!signingAllowed || !hasArtifact) { return; }
    signingButtons.forEach(function (button) {
      button.disabled = false;
    });
  }

  function showReady(payload) {
    setHidden(spinner, true);
    setHidden(errorNote, true);
    setHidden(timeoutNote, true);
    setFormVisible(retryForm, false);
    setFormVisible(generateForm, false);
    setHidden(pendingCallout, true);
    if (statusLabel) { statusLabel.textContent = labels.ready; }
    if (downloadLink) {
      // The page pre-renders the authorized download href, so a POST that
      // returns ready without a URL (e.g. a job that finished before the
      // response was built) can still reveal the link. A payload URL wins
      // when present because it carries the same server-derived next.
      if (payload && payload.download_url) {
        downloadLink.href = payload.download_url;
      }
      setHidden(downloadLink, false);
    }
    setHidden(disabledDownload, true);
    unlockSigning();
  }

  function showPending() {
    setHidden(spinner, false);
    setHidden(errorNote, true);
    setHidden(timeoutNote, true);
    setFormVisible(retryForm, false);
    setFormVisible(generateForm, false);
    setHidden(pendingCallout, false);
    if (statusLabel) { statusLabel.textContent = labels.pending; }
  }

  function showRecovery(status) {
    setHidden(spinner, true);
    setHidden(pendingCallout, true);
    var retry = ensureRetryControl();
    if (status === "failed") {
      setHidden(errorNote, false);
      setHidden(timeoutNote, true);
      setFormVisible(retry, true);
      if (statusLabel) { statusLabel.textContent = labels.failed; }
    } else if (status === "stale_pending") {
      setHidden(errorNote, true);
      setHidden(timeoutNote, false);
      if (timeoutNote) { timeoutNote.textContent = timeoutMessage; }
      setFormVisible(retry, true);
      if (statusLabel) {
        statusLabel.textContent = labels.stale_pending;
      }
    } else {
      showUnknown(timeoutMessage);
    }
  }

  function showUnknown(message) {
    // Timeout or request failure: the outcome is unknown, so do not offer a
    // retry that could duplicate a job. Only reload guidance is shown.
    setHidden(spinner, true);
    setHidden(errorNote, true);
    setHidden(timeoutNote, false);
    if (timeoutNote) { timeoutNote.textContent = message || timeoutMessage; }
    setFormVisible(retryForm, false);
    setFormVisible(generateForm, false);
    setHidden(pendingCallout, true);
  }

  function applyPayload(payload) {
    var status = (payload && payload.status) || "";
    if (status === "ready") {
      showReady(payload);
      stopPolling();
      return;
    }
    if (status === "pending") {
      showPending();
      return;
    }
    if (status === "failed" || status === "stale_pending") {
      showRecovery(status);
      stopPolling();
      return;
    }
    setHidden(spinner, true);
    setHidden(errorNote, true);
    setHidden(timeoutNote, true);
    setHidden(pendingCallout, true);
    if (statusLabel) {
      statusLabel.textContent = labels[status] || status;
    }
    setFormVisible(
      generateForm, Boolean(payload && payload.can_generate)
    );
    setFormVisible(retryForm, Boolean(payload && payload.can_retry));
  }

  function schedulePoll() {
    if (stopped || timer !== null) { return; }
    timer = window.setTimeout(function () {
      timer = null;
      pollOnce();
    }, pollInterval);
  }

  function pollOnce() {
    if (stopped || !statusUrl) { return; }
    attempts += 1;
    if (attempts > maxAttempts) {
      showUnknown(timeoutMessage);
      stopPolling();
      return;
    }
    window.fetch(statusUrl, {
      method: "GET",
      credentials: "same-origin",
      headers: {
        "X-Requested-With": "XMLHttpRequest",
        "Accept": "application/json"
      }
    }).then(function (response) {
      if (!response.ok) { throw new Error("status request failed"); }
      return response.json();
    }).then(function (payload) {
      applyPayload(payload);
      if (!stopped && payload && payload.status === "pending") {
        schedulePoll();
      }
    }).catch(function () {
      showUnknown(errorMessage);
      stopPolling();
    });
  }

  function formEndpoint(form) {
    // A form control named "action" shadows HTMLFormElement.action through
    // the form's named property access, and these forms carry exactly that
    // submit button — so `form.action` is an element, not a URL. Reading the
    // attribute bypasses the shadowing and keeps the normal POST target.
    return form.getAttribute("action") || window.location.href;
  }

  function isSubmitControl(control) {
    // Both a <button type="submit"> and an <input type="submit"> are
    // submit-only: a form serialization never includes them.
    if (control.tagName === "BUTTON") {
      return (control.getAttribute("type") || "submit").toLowerCase() === "submit";
    }
    if (control.tagName === "INPUT") {
      return (control.getAttribute("type") || "").toLowerCase() === "submit";
    }
    return false;
  }

  function submitControls(form) {
    var candidates = form.querySelectorAll("button, input");
    var found = [];
    for (var index = 0; index < candidates.length; index += 1) {
      if (isSubmitControl(candidates[index])) { found.push(candidates[index]); }
    }
    return found;
  }

  function submitterButton(form, submitter) {
    if (submitter && submitter.name) { return submitter; }
    // An implicit (keyboard) submission can reach the handler without a
    // submitter element. The dispatch value lives only on this form's submit
    // control, so fall back to the one whose value matches the form's
    // declared PDF action. Compare values in code rather than interpolating
    // the attribute into a selector.
    var action = form.getAttribute("data-pdf-action") || "";
    var controls = submitControls(form);
    var fallback = null;
    for (var index = 0; index < controls.length; index += 1) {
      var control = controls[index];
      if (!control.name) { continue; }
      if (!fallback) { fallback = control; }
      if (control.value === action) { return control; }
    }
    return fallback;
  }

  function formCarriesField(form, fieldName) {
    var controls = form.querySelectorAll("input, button, textarea, select");
    for (var index = 0; index < controls.length; index += 1) {
      var control = controls[index];
      if (control.name !== fieldName) { continue; }
      if (isSubmitControl(control)) { continue; }
      return true;
    }
    return false;
  }

  function buildPostBody(form, submitter) {
    var data = new FormData(form);
    // A browser adds the clicked submit button to the submitted data, but
    // FormData(form) never does. Both PDF forms carry `action` only on their
    // submit button, so without this the endpoint cannot dispatch and answers
    // with its HTML redirect instead of the JSON contract.
    var button = submitterButton(form, submitter);
    if (!button || !button.name) { return data; }
    if (formCarriesField(form, button.name)) { return data; }
    if (typeof data.has === "function" && data.has(button.name)) {
      return data;
    }
    data.append(button.name, button.value);
    return data;
  }

  function submitForm(form, submitter) {
    if (!form || posting) { return; }
    // Serialize before disabling the controls so the payload matches what the
    // staff member actually clicked.
    var body = buildPostBody(form, submitter);
    posting = true;
    setButtonsDisabled(form, true);
    window.fetch(formEndpoint(form), {
      method: "POST",
      credentials: "same-origin",
      body: body,
      headers: {
        "X-Requested-With": "XMLHttpRequest",
        "Accept": "application/json"
      }
    }).then(function (response) {
      return response.json().then(function (payload) {
        return { ok: response.ok, payload: payload };
      });
    }).then(function (result) {
      posting = false;
      setButtonsDisabled(form, false);
      if (!result.ok) {
        var message =
          (result.payload && result.payload.error) || errorMessage;
        setHidden(spinner, true);
        setHidden(timeoutNote, true);
        setHidden(pendingCallout, true);
        if (errorNote) {
          errorNote.textContent = message;
          setHidden(errorNote, false);
        }
        // A refused request is definitive; replaying the same form is blind.
        setFormVisible(retryForm, false);
        setFormVisible(generateForm, false);
        stopPolling();
        return;
      }
      attempts = 0;
      stopped = false;
      applyPayload(result.payload);
      if (result.payload && result.payload.status === "pending") {
        schedulePoll();
      }
    }).catch(function () {
      posting = false;
      setButtonsDisabled(form, false);
      showUnknown(errorMessage);
      stopPolling();
    });
  }

  [generateForm, retryForm].forEach(function (form) {
    if (!form) { return; }
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      submitForm(form, event && event.submitter ? event.submitter : null);
    });
  });

  if (initialReady) {
    return;
  }
  if (initialStatus === "pending") {
    showPending();
    schedulePoll();
  } else if (initialStatus === "failed") {
    showRecovery("failed");
  } else if (initialStatus === "stale_pending") {
    showRecovery("stale_pending");
  }
})();
