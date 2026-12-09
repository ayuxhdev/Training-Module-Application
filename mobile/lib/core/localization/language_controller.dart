import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:training_app/core/network/dio_client.dart';
import 'package:training_app/core/providers/core_providers.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';

enum LanguageFailure { load, save }

class LanguageState {
  const LanguageState({
    this.language = 'en',
    this.loading = false,
    this.failure,
  });

  final String language;
  final bool loading;
  final LanguageFailure? failure;

  Locale get locale => Locale(language);
}

final languageControllerProvider =
    NotifierProvider<LanguageController, LanguageState>(LanguageController.new);

class LanguageController extends Notifier<LanguageState> {
  String _guestLanguage = 'en';
  String? _owner;
  int _revision = 0;

  ApiClient get _api => ref.read(apiClientProvider);

  @override
  LanguageState build() {
    ref.listen<AuthState>(
      authControllerProvider,
      (_, next) => _accountChanged(next),
    );
    scheduleMicrotask(() {
      if (ref.mounted) _accountChanged(ref.read(authControllerProvider));
    });
    return const LanguageState();
  }

  bool _current(int revision, String? owner) =>
      ref.mounted && revision == _revision && owner == _owner;

  void _accountChanged(AuthState auth) {
    final owner = auth is AuthAuthenticated
        ? auth.identity.userId.toString()
        : null;
    if (owner == _owner) return;
    _owner = owner;
    final revision = ++_revision;
    _apply(_guestLanguage, loading: owner != null);
    if (owner != null) unawaited(_load(revision, owner));
  }

  void _apply(
    String language, {
    bool loading = false,
    LanguageFailure? failure,
  }) {
    _api.dio.options.headers['Accept-Language'] = language;
    state = LanguageState(
      language: language,
      loading: loading,
      failure: failure,
    );
  }

  String _responseLanguage(dynamic data) {
    final language = data is Map ? data['language'] : null;
    if (language != 'en' && language != 'hi') {
      throw const FormatException('Invalid language preference response.');
    }
    return language as String;
  }

  Future<void> _load(int revision, String owner) async {
    try {
      final response = await _api.dio.get('/language-preference/');
      if (_current(revision, owner)) _apply(_responseLanguage(response.data));
    } catch (_) {
      if (_current(revision, owner)) {
        _apply(state.language, failure: LanguageFailure.load);
      }
    }
  }

  Future<void> retry() async {
    final owner = _owner;
    if (owner == null || state.loading) return;
    final revision = ++_revision;
    _apply(state.language, loading: true);
    await _load(revision, owner);
  }

  Future<void> select(String language) async {
    if ((language != 'en' && language != 'hi') || state.loading) return;
    final owner = _owner;
    final revision = ++_revision;
    if (owner == null) {
      _guestLanguage = language;
      _apply(language);
      return;
    }
    final previous = state.language;
    _apply(previous, loading: true);
    try {
      final response = await _api.dio.put(
        '/language-preference/',
        data: {'language': language},
      );
      if (!_current(revision, owner)) return;
      _apply(_responseLanguage(response.data));
    } catch (_) {
      if (_current(revision, owner)) {
        _apply(previous, failure: LanguageFailure.save);
      }
    }
  }
}
