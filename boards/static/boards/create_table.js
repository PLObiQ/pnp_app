(() => {
    const form = document.getElementById('create-table-form');
    if (!form) return;

    const button = document.getElementById('bgg-fetch');
    const queryInput = form.elements['bgg_query'];
    const message = document.getElementById('bgg-message');
    const preview = document.getElementById('bgg-preview');
    const previewImage = document.getElementById('bgg-preview-image');
    const previewLink = document.getElementById('bgg-preview-link');
    const previewMissing = document.getElementById('bgg-preview-missing');
    const csrfToken = form.querySelector('[name=csrfmiddlewaretoken]').value;

    const hasValue = (value) => value !== null && value !== undefined && String(value).trim() !== '';

    const isHttpsUrl = (value) => {
      try {
        return new URL(value).protocol === 'https:';
      } catch (error) {
        return false;
      }
    };

    const isBggImageUrl = (value) => {
      try {
        const url = new URL(value);
        if (url.protocol !== 'https:' || url.username || url.password) {
          return false;
        }
        return [
          'geekdo-images.com',
          'boardgamegeek.com',
        ].some((domain) => (
          url.hostname === domain || url.hostname.endsWith(`.${domain}`)
        ));
      } catch (error) {
        return false;
      }
    };

    const feedbackFor = (name) => form.querySelector(`[data-bgg-feedback="${name}"]`);

    const showFeedback = (name, text) => {
      const element = feedbackFor(name);
      if (!element) return;
      element.textContent = text;
      element.classList.remove('hidden');
    };

    const clearFeedback = (name) => {
      const element = feedbackFor(name);
      if (!element) return;
      element.textContent = '';
      element.classList.add('hidden');
    };

    const setField = (name, value, missingText = 'BGG nie udostępnia tej informacji.') => {
      const field = form.elements[name];
      if (!field) return false;
      if (!hasValue(value)) {
        showFeedback(name, missingText);
        return false;
      }
      field.value = value;
      clearFeedback(name);
      return true;
    };

    const showMessage = (text, kind = 'info') => {
      const classes = {
        error: 'alert-error',
        success: 'alert-success',
        warning: 'alert-warning',
        info: 'alert-info',
      };
      message.textContent = text;
      message.className = `mt-3 alert ${classes[kind] || classes.info}`;
    };

    const showPreview = (data) => {
      const thumbnail = data.thumbnail;
      if (!hasValue(thumbnail) || !isBggImageUrl(thumbnail)) {
        preview.classList.add('hidden');
        preview.classList.remove('flex');
        previewImage.removeAttribute('src');
        previewMissing.textContent = 'BGG nie udostępnia miniaturki dla tej gry.';
        previewMissing.classList.remove('hidden');
        return;
      }
      previewMissing.classList.add('hidden');
      previewImage.onerror = () => {
        preview.classList.add('hidden');
        preview.classList.remove('flex');
        previewMissing.textContent = 'Nie udało się wczytać miniaturki z BGG.';
        previewMissing.classList.remove('hidden');
      };
      previewImage.src = thumbnail;
      previewLink.href = isHttpsUrl(data.bgg_url)
        ? data.bgg_url
        : 'https://boardgamegeek.com';
      preview.classList.remove('hidden');
      preview.classList.add('flex');
    };

    const applyData = (data) => {
      setField('name', data.name);
      setField('min_players', data.min_players);
      setField('max_players', data.max_players);
      if (hasValue(data.weight)) {
        const weight = Number.parseFloat(data.weight);
        setField('weight', Number.isFinite(weight) ? weight.toFixed(2) : data.weight);
      } else {
        showFeedback('weight', 'BGG nie udostępnia tej informacji.');
      }
      setField('length_minutes', data.playing_time);
      setField('link', data.bgg_url);
      setField('bgg_id', data.bgg_id);
      setField('bgg_thumbnail', isBggImageUrl(data.thumbnail) ? data.thumbnail : '');

      const hasBest = setField(
        'best_players',
        data.best_players,
        'BGG nie udostępnia rekomendacji Best.',
      );
      if (hasBest) {
        const maxPlayers = Number.parseInt(form.elements['max_players'].value, 10);
        const bestPlayers = Number.parseInt(data.best_players, 10);
        const threshold = Number.isFinite(maxPlayers) && maxPlayers > 0
          ? Math.min(bestPlayers, maxPlayers)
          : bestPlayers;
        setField('reservation_threshold', threshold);
      } else {
        showFeedback(
          'reservation_threshold',
          'BGG nie udostępnia Best — uzupełnij próg rezerwacji ręcznie.',
        );
      }

      showPreview(data);
    };

    button.addEventListener('click', async () => {
      const query = queryInput.value.trim();
      if (!query) {
        showMessage('Podaj ID lub URL gry z BoardGameGeek.', 'error');
        queryInput.focus();
        return;
      }

      button.disabled = true;
      button.textContent = 'Pobieram…';
      showMessage('Pobieram dane z BoardGameGeek…', 'info');

      try {
        const response = await fetch(button.dataset.url, {
          method: 'POST',
          headers: {
            'X-CSRFToken': csrfToken,
            'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8',
          },
          body: new URLSearchParams({ bgg_query: query }),
        });
        const data = await response.json().catch(() => ({
          error: 'BoardGameGeek zwróciło nieczytelną odpowiedź.',
        }));
        if (!response.ok) {
          throw new Error(data.error || 'Nie udało się pobrać danych z BoardGameGeek.');
        }
        applyData(data);
        const label = data.name || `ID ${data.bgg_id}`;
        showMessage(`Pobrano dane gry „${label}”.`, 'success');
      } catch (error) {
        showMessage(error.message, 'error');
      } finally {
        button.disabled = false;
        button.textContent = 'Pobierz grę';
      }
    });
  })();
