(() => {
  const state = {
    sessionId: null,
    userId: "web-traveler",
    pendingConfirmationCallId: null,
    pendingInvocationId: null,
    itineraryTitle: "",
    itineraryRows: [],
    tripProfile: null,
  };

  const els = {
    mainLayout: document.getElementById("mainLayout"),
    rightPanel: document.getElementById("rightPanel"),
    sessionLabel: document.getElementById("sessionLabel"),
    newTripBtn: document.getElementById("newTripBtn"),
    chatLog: document.getElementById("chatLog"),
    quickBasics: document.getElementById("quickBasics"),
    basicCity: document.getElementById("basicCity"),
    basicFromDate: document.getElementById("basicFromDate"),
    basicToDate: document.getElementById("basicToDate"),
    basicGroupSize: document.getElementById("basicGroupSize"),
    basicDietary: document.getElementById("basicDietary"),
    starterChips: document.getElementById("starterChips"),
    chatForm: document.getElementById("chatForm"),
    chatInput: document.getElementById("chatInput"),
    sendChatBtn: document.getElementById("sendChatBtn"),
    tripSnapshotCard: document.getElementById("tripSnapshotCard"),
    tripSnapshotGrid: document.getElementById("tripSnapshotGrid"),
    hitlCard: document.getElementById("hitlCard"),
    hitlHint: document.getElementById("hitlHint"),
    blueprintSummary: document.getElementById("blueprintSummary"),
    hitlFeedback: document.getElementById("hitlFeedback"),
    approveBtn: document.getElementById("approveBtn"),
    rejectBtn: document.getElementById("rejectBtn"),
    itineraryCard: document.getElementById("itineraryCard"),
    itineraryTitle: document.getElementById("itineraryTitle"),
    itineraryMeta: document.getElementById("itineraryMeta"),
    downloadPdfBtn: document.getElementById("downloadPdfBtn"),
    budgetBarWrap: document.getElementById("budgetBarWrap"),
    budgetSpentLabel: document.getElementById("budgetSpentLabel"),
    budgetTotalLabel: document.getElementById("budgetTotalLabel"),
    budgetFill: document.getElementById("budgetFill"),
    itineraryContainer: document.getElementById("itineraryContainer"),
  };

  let progressRow = null;
  let progressList = null;

  function revealRightPanel() {
    els.mainLayout.classList.remove("layout-centered");
    els.rightPanel.classList.remove("hidden");
  }

  function appendMessage(role, text) {
    if (!text) return;
    const row = document.createElement("div");
    row.className = `msg-row ${role === "user" ? "user" : "agent"}`;

    const avatar = document.createElement("span");
    avatar.className = `avatar ${role === "user" ? "avatar-user" : "avatar-agent"}`;
    avatar.textContent = role === "user" ? "🧳" : "🧭";

    const bubble = document.createElement("div");
    bubble.className = `msg msg-text ${role === "user" ? "msg-user" : "msg-agent"}`;
    bubble.textContent = text;

    row.appendChild(avatar);
    row.appendChild(bubble);
    els.chatLog.appendChild(row);
    els.chatLog.scrollTop = els.chatLog.scrollHeight;
  }

  function startProgressFeed(initialStep) {
    removeProgressFeed();
    progressRow = document.createElement("div");
    progressRow.className = "msg-row agent";
    progressRow.innerHTML = `
      <span class="avatar avatar-agent">🧭</span>
      <div class="progress-box">
        <p class="progress-title">Working on your trip...</p>
        <ul class="progress-steps"></ul>
      </div>
    `;
    progressList = progressRow.querySelector(".progress-steps");
    els.chatLog.appendChild(progressRow);
    addProgressStep(initialStep || "Reading your trip request...");
  }

  function addProgressStep(stepText) {
    if (!progressList || !stepText) return;
    const prevActive = progressList.querySelector(".progress-step.active");
    if (prevActive) {
      if (prevActive.dataset.text === stepText) return;
      prevActive.classList.remove("active");
      prevActive.classList.add("done");
      const icon = prevActive.querySelector(".step-icon");
      if (icon) {
        icon.classList.remove("pulse");
        icon.textContent = "✓";
      }
    }
    const li = document.createElement("li");
    li.className = "progress-step active";
    li.dataset.text = stepText;
    li.innerHTML = `<span class="step-icon pulse">●</span><span></span>`;
    li.querySelector("span:last-child").textContent = stepText;
    progressList.appendChild(li);
    els.chatLog.scrollTop = els.chatLog.scrollHeight;
  }

  function removeProgressFeed() {
    if (progressRow) {
      progressRow.remove();
      progressRow = null;
      progressList = null;
    }
  }

  function setBusy(busy, initialStep) {
    els.sendChatBtn.disabled = busy;
    els.approveBtn.disabled = busy;
    els.rejectBtn.disabled = busy;
    if (busy) {
      startProgressFeed(initialStep);
    } else {
      removeProgressFeed();
    }
  }

  function renderTripSnapshot(profile) {
    if (!profile) return;
    els.tripSnapshotCard.classList.remove("hidden");
    const group = profile.group || {};
    const dietary = profile.dietary || {};
    const pills = [
      `<strong>Destination:</strong> ${profile.destination}`,
      `<strong>Stay:</strong> ${profile.stay_location}`,
      `<strong>Dates:</strong> ${profile.start_date} → ${profile.end_date}`,
      `<strong>Budget:</strong> ${profile.total_budget} ${profile.currency}`,
      `<strong>Group:</strong> ${group.adults || 1} adults` +
        (group.kids_ages && group.kids_ages.length ? `, kids (${group.kids_ages.join(", ")})` : "") +
        (group.seniors ? `, ${group.seniors} senior(s)` : ""),
      `<strong>Pace:</strong> ${group.recommended_pace || "balanced"}`,
    ];
    if (dietary.restrictions && dietary.restrictions.length) {
      pills.push(`<strong>Dietary:</strong> ${dietary.restrictions.join(", ")}`);
    }
    if (dietary.allergies && dietary.allergies.length) {
      pills.push(`<strong>Allergies:</strong> ${dietary.allergies.join(", ")}`);
    }
    els.tripSnapshotGrid.innerHTML = pills
      .map((p) => `<div class="snap-pill">${p}</div>`)
      .join("");
  }

  function renderBlueprint(bp) {
    revealRightPanel();
    els.hitlCard.classList.remove("hidden");
    if (!bp) {
      els.blueprintSummary.innerHTML = `<p>Please confirm whether you'd like me to build your full day-by-day schedule table.</p>`;
      return;
    }

    const daysHtml = (bp.days || [])
      .map((d) => {
        const dateStr = d.date_str || d.date || "";
        const attractions = d.planned_attractions || d.attractions || d.stops || [];
        const meals = d.planned_meals || d.meals || d.dining || [];
        const dayCost = d.estimated_day_cost ?? d.estimated_cost ?? d.cost ?? "—";
        const maxLeg = d.max_leg_distance_km ?? d.max_distance_km ?? d.max_leg_km ?? "—";
        return `
        <div class="blueprint-day">
          <strong>Day ${d.day_number} (${d.weekday || ""}${dateStr ? `, ${dateStr}` : ""}) — ${d.theme || ""}</strong><br/>
          Attractions: ${Array.isArray(attractions) && attractions.length ? attractions.join(", ") : "None"}<br/>
          Dining: ${Array.isArray(meals) && meals.length ? meals.join(", ") : "None"}<br/>
          Est. Day Cost: ${dayCost} ${bp.currency || "USD"} · Max Leg: ${maxLeg} km
        </div>`;
      })
      .join("");

    els.blueprintSummary.innerHTML = `
      <p><strong>${bp.destination}</strong> (Base: ${bp.stay_location}) · Est. Total: <strong>${bp.estimated_total_cost} / ${bp.total_budget} ${bp.currency}</strong></p>
      <p><em>Pacing:</em> ${bp.pacing_summary}</p>
      <p><em>Dietary:</em> ${bp.dietary_summary}</p>
      ${daysHtml}
    `;
  }

  function renderItineraryTable(title, rows, profile) {
    if (!rows || rows.length === 0) return;

    state.itineraryTitle = title || "Day-by-Day Itinerary";
    state.itineraryRows = rows;
    state.tripProfile = profile || state.tripProfile;

    revealRightPanel();
    els.itineraryCard.classList.remove("hidden");

    const currency = (profile && profile.currency) || "USD";
    const totalBudget = (profile && Number(profile.total_budget)) || 0;
    const totalSpent = rows.reduce((acc, r) => acc + Number(r.estimated_cost || 0), 0);

    els.itineraryTitle.textContent = title || "🗺️ Your Day-by-Day Itinerary";
    els.itineraryMeta.textContent = profile
      ? `${profile.destination} · Staying at ${profile.stay_location} · ${profile.start_date} to ${profile.end_date}`
      : "";
    els.downloadPdfBtn.classList.remove("hidden");

    if (totalBudget > 0) {
      els.budgetBarWrap.classList.remove("hidden");
      const pct = Math.min(100, Math.round((totalSpent / totalBudget) * 100));
      els.budgetSpentLabel.textContent = `Estimated Spend: ${totalSpent.toFixed(2)} ${currency}`;
      els.budgetTotalLabel.textContent = `Total Budget: ${totalBudget.toFixed(2)} ${currency}`;
      els.budgetFill.style.width = `${pct}%`;
      els.budgetFill.classList.toggle("over", totalSpent > totalBudget);
    }

    const byDay = {};
    rows.forEach((r) => {
      byDay[r.day_number] = byDay[r.day_number] || [];
      byDay[r.day_number].push(r);
    });

    const html = Object.keys(byDay)
      .sort((a, b) => Number(a) - Number(b))
      .map((dayNum) => {
        const dayRows = byDay[dayNum];
        const head = dayRows[0];
        const bodyRows = dayRows
          .map(
            (r) => `
          <tr>
            <td>${r.time_slot}</td>
            <td><strong>${r.place_name}</strong></td>
            <td>${r.category}</td>
            <td>${r.opening_hours}<br/><span class="muted">${r.open_days}</span></td>
            <td>${r.distance_from_previous}<br/><span class="muted">~${r.travel_time_minutes} min</span></td>
            <td>${Number(r.estimated_cost).toFixed(2)} ${currency}</td>
            <td>${Number(r.running_budget_remaining).toFixed(2)} ${currency}</td>
            <td>${r.group_and_dietary_notes || "-"}</td>
          </tr>`
          )
          .join("");
        return `
          <div class="day-section">
            <h3>Day ${dayNum} — ${head.weekday} (${head.date_str})</h3>
            <div class="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Time Slot</th>
                    <th>Place / Restaurant</th>
                    <th>Category</th>
                    <th>Opening Hours &amp; Days</th>
                    <th>Distance &amp; Transit</th>
                    <th>Est. Cost</th>
                    <th>Budget Left</th>
                    <th>Group &amp; Dietary Notes</th>
                  </tr>
                </thead>
                <tbody>${bodyRows}</tbody>
              </table>
            </div>
          </div>`;
      })
      .join("");

    els.itineraryContainer.innerHTML = html;
  }

  function applyResponse(data) {
    if (data.session_id) {
      state.sessionId = data.session_id;
      els.sessionLabel.textContent = "Planning your trip";
    }
    if (data.trip_profile) {
      renderTripSnapshot(data.trip_profile);
    }
    if (data.reply) {
      appendMessage("agent", data.reply);
    }
    if (data.pending_confirmation && data.pending_confirmation.call_id) {
      state.pendingConfirmationCallId = data.pending_confirmation.call_id;
      state.pendingInvocationId = data.pending_confirmation.invocation_id || null;
      renderBlueprint(data.pending_blueprint);
    } else {
      state.pendingConfirmationCallId = null;
      state.pendingInvocationId = null;
      els.hitlCard.classList.add("hidden");
    }
    if (data.itinerary_rows && data.itinerary_rows.length > 0) {
      renderItineraryTable(
        data.itinerary_title,
        data.itinerary_rows,
        data.trip_profile
      );
    }
  }

  async function streamPlannerEndpoint(url, payload, initialStep) {
    setBusy(true, initialStep);
    try {
      const res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        const raw = await res.text();
        throw new Error(raw || `HTTP ${res.status}`);
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let finalPayload = null;

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        const frames = buffer.split("\n\n");
        buffer = frames.pop() || "";
        for (const frame of frames) {
          let eventType = "message";
          let dataLine = "";
          for (const line of frame.split("\n")) {
            if (line.startsWith("event:")) eventType = line.slice(6).trim();
            else if (line.startsWith("data:")) dataLine += line.slice(5).trim();
          }
          if (!dataLine) continue;
          const parsed = JSON.parse(dataLine);
          if (eventType === "progress" && parsed.step) {
            addProgressStep(parsed.step);
          } else if (eventType === "done") {
            finalPayload = parsed;
          } else if (eventType === "error") {
            throw new Error(parsed.detail || "Something went wrong while planning your trip.");
          }
        }
      }

      setBusy(false);
      if (finalPayload) {
        applyResponse(finalPayload);
      }
    } catch (err) {
      setBusy(false);
      appendMessage("agent", `Oops, something went wrong: ${err.message}`);
    }
  }

  async function sendChatMessage(message) {
    if (els.starterChips) els.starterChips.classList.add("hidden");
    appendMessage("user", message);
    await streamPlannerEndpoint(
      "/api/planner/chat/stream",
      {
        message,
        user_id: state.userId,
        session_id: state.sessionId,
      },
      "Reading your trip details..."
    );
  }

  async function sendConfirmation(confirmed) {
    if (!state.pendingConfirmationCallId || !state.sessionId) return;
    const feedback = els.hitlFeedback.value.trim();
    appendMessage(
      "user",
      confirmed
        ? "Looks great — please build the full day-by-day schedule!"
        : `Could you tweak a few things? ${feedback || "Please adjust the outline."}`
    );
    els.hitlFeedback.value = "";
    await streamPlannerEndpoint(
      "/api/planner/confirm/stream",
      {
        user_id: state.userId,
        session_id: state.sessionId,
        confirmation_call_id: state.pendingConfirmationCallId,
        invocation_id: state.pendingInvocationId,
        confirmed,
        feedback,
      },
      confirmed
        ? "Building your final day-by-day schedule table..."
        : "Updating your trip outline with your feedback..."
    );
  }

  let basicsSent = false;

  function buildCombinedMessage(chatText) {
    const city = els.basicCity ? els.basicCity.value.trim() : "";
    const fromDate = els.basicFromDate ? els.basicFromDate.value.trim() : "";
    const toDate = els.basicToDate ? els.basicToDate.value.trim() : "";
    const groupSize = els.basicGroupSize ? els.basicGroupSize.value.trim() : "";
    const dietary = els.basicDietary ? els.basicDietary.value.trim() : "";

    const parts = [];
    if (!basicsSent && (city || fromDate || toDate)) {
      if (city) parts.push(`City: ${city}.`);
      if (fromDate && toDate) parts.push(`Dates: ${fromDate} to ${toDate}.`);
      else if (fromDate) parts.push(`Start date: ${fromDate}.`);
      if (groupSize) parts.push(`Group size: ${groupSize} traveler(s).`);
      if (dietary && dietary !== "No restrictions") parts.push(`Dietary preference: ${dietary}.`);
      basicsSent = true;
      if (els.quickBasics) els.quickBasics.classList.add("hidden");
    }
    if (chatText) parts.push(chatText);
    return parts.join(" ").trim();
  }

  // Starter chips prefill both the quick basics fields and the chatbox so the user can edit before sending.
  els.starterChips.querySelectorAll(".chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      const prompt = chip.getAttribute("data-prompt") || "";
      if (els.basicCity) els.basicCity.value = chip.getAttribute("data-city") || "";
      if (els.basicFromDate) els.basicFromDate.value = chip.getAttribute("data-from") || "";
      if (els.basicToDate) els.basicToDate.value = chip.getAttribute("data-to") || "";
      if (els.basicGroupSize) els.basicGroupSize.value = chip.getAttribute("data-group") || "2";
      if (els.basicDietary) els.basicDietary.value = chip.getAttribute("data-dietary") || "No restrictions";
      els.chatInput.value = prompt;
      els.chatInput.focus();
      els.chatInput.setSelectionRange(prompt.length, prompt.length);
    });
  });

  els.chatForm.addEventListener("submit", (e) => {
    e.preventDefault();
    const rawChat = els.chatInput.value.trim();
    const combined = buildCombinedMessage(rawChat);
    if (!combined) return;
    els.chatInput.value = "";
    sendChatMessage(combined);
  });

  els.chatInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      els.chatForm.requestSubmit();
    }
  });

  els.newTripBtn.addEventListener("click", () => {
    window.location.reload();
  });

  els.approveBtn.addEventListener("click", () => sendConfirmation(true));
  els.rejectBtn.addEventListener("click", () => sendConfirmation(false));

  function buildPdfFilename(profile) {
    const dest = ((profile && profile.destination) || "trip").split(",")[0].trim().toLowerCase();
    const citySlug = dest.replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "") || "trip";
    const from = ((profile && profile.start_date) || "start").replace(/[^0-9-]/g, "");
    const to = ((profile && profile.end_date) || "end").replace(/[^0-9-]/g, "");
    return `${citySlug}-${from}-${to}.pdf`;
  }

  els.downloadPdfBtn.addEventListener("click", async () => {
    if (!state.itineraryRows || state.itineraryRows.length === 0) return;
    els.downloadPdfBtn.disabled = true;
    try {
      const res = await fetch("/api/planner/export-pdf", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          trip_title: state.itineraryTitle || "Travel Itinerary",
          trip_profile: state.tripProfile || {},
          rows: state.itineraryRows,
        }),
      });
      if (!res.ok) throw new Error(await res.text());
      const blob = await res.blob();
      const filename = res.headers.get("X-Pdf-Filename") || buildPdfFilename(state.tripProfile);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      appendMessage("agent", `Could not generate PDF: ${err.message}`);
    } finally {
      els.downloadPdfBtn.disabled = false;
    }
  });
})();
