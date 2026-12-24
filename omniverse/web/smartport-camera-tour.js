// One playback id per task/lens change. Settings, pause and telemetry polls
// can continue without restarting the camera move.
window.sim2realCinema = function (get, restart) {
  const stage = get('stage'), frame = get('frame');
  const overlay = document.createElement('div');
  overlay.className = 'camera-tour';
  overlay.innerHTML = `
    <div class="tour-pin" aria-hidden="true"><span></span></div>
    <div class="tour-caption">
      <div><small></small><strong></strong></div>
      <button type="button">跳过运镜</button>
    </div>
    <div class="tour-progress"></div>`;
  const pin = overlay.querySelector('.tour-pin'), skip = overlay.querySelector('button');
  const phase = overlay.querySelector('small'), title = overlay.querySelector('strong');
  const progress = overlay.querySelector('.tour-progress');
  const transition = document.createElement('canvas');
  transition.className = 'tour-dissolve';
  transition.setAttribute('aria-hidden', 'true');
  stage.append(transition, overlay);
  const replay = document.createElement('button');
  replay.className = 'button button-small';
  replay.type = 'button';
  replay.textContent = '重看运镜';
  get('spec').after(replay);
  let key, camera, subject, id, fade, spectator;

  function hide() {
    fade?.cancel();
    fade = null;
    transition.hidden = overlay.hidden = replay.hidden = true;
  }
  hide();
  skip.onclick = () => {
    id = 0;
    skip.disabled = true;
    freeze();
  };
  replay.onclick = () => {
    key = null;
    restart();
  };

  function freeze() {
    if (!transition.hidden || !frame.naturalWidth) return;
    transition.width = frame.naturalWidth;
    transition.height = frame.naturalHeight;
    transition.getContext('2d').drawImage(frame, 0, 0);
    transition.hidden = false;
  }

  function show(tour) {
    if (!tour) {
      id = 0;
      overlay.hidden = true;
      replay.hidden = spectator;
      if (!transition.hidden && !fade) {
        fade = transition.animate([{opacity:1}, {opacity:0}],
          {duration:640, easing:'ease-in-out'});
        fade.onfinish = () => { transition.hidden = true; };
      }
      return false;
    }
    const {phase: shot, mount, virtual, marker, progress: t} = tour;
    overlay.hidden = false;
    replay.hidden = true;
    const name = virtual ? '观察位' : camera;
    phase.textContent = name + '  /  ' + (shot === 'wide' ? '远景' : '中景');
    title.textContent = shot === 'wide' ? mount : subject;
    progress.style.transform = 'scaleX(' + t + ')';
    pin.hidden = shot === 'handoff';
    if (!pin.hidden) {
      pin.firstElementChild.textContent = name;
      pin.style.left = marker[0] * 100 + '%';
      pin.style.top = marker[1] * 100 + '%';
      pin.classList.toggle('left', marker[0] > .72);
    }
    if (shot === 'handoff') freeze();
    return true;
  }

  return {
    select(task, lens, description, overview = false) {
      hide();
      camera = lens;
      spectator = overview;
      subject = description;
      const next = task + '/' + lens;
      id = !overview && key !== next ? 1 + Math.floor(Math.random() * 2147483646) : 0;
      key = next;
      skip.disabled = false;
    },
    reset() { key = null; hide(); },
    options: () => id ? {tour:id} : {},
    hide, show,
  };
};
