import 'package:flutter/material.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/core/presentation/components/error_view.dart';
import 'package:training_app/core/presentation/components/gardens_need_logo.dart';
import 'package:training_app/core/presentation/components/loading_view.dart';
import 'package:training_app/features/management/presentation/controllers/management_controller.dart';

class AppShell extends ConsumerWidget {
  final Widget child;
  final String location;

  const AppShell({super.key, required this.child, required this.location});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final authState = ref.watch(authControllerProvider);

    if (authState is AuthInitial || authState is AuthLoading) {
      return const Scaffold(
        body: LoadingView(
          message: 'Checking your account',
          branding: GardensNeedLogo(width: 144, height: 72),
        ),
      );
    }

    if (authState is AuthError) {
      return Scaffold(
        body: ErrorView(
          title: 'Authentication unavailable',
          message: authState.error.message,
          onRetry: () =>
              ref.read(authControllerProvider.notifier).retryAuthentication(),
        ),
      );
    }

    if (authState is AuthUnauthenticated &&
        ref
            .read(authControllerProvider.notifier)
            .canRecoverLessonDraft(location)) {
      // Keep the owned local draft mounted, without authenticated navigation.
      return Scaffold(body: child);
    }

    if (authState is! AuthAuthenticated) return const SizedBox.shrink();
    final identity = authState.identity;
    final canAccessWorkspace = canOpenManagementWorkspace(identity);
    final dashboardPath = identity.dashboardPath;
    final paths = [
      ?dashboardPath,
      if (identity.canLearn) '/learning',
      if (identity.canLearn) '/development',
      if (canAccessWorkspace) '/workspace',
      '/profile',
    ];
    final destinations = [
      if (dashboardPath != null)
        NavigationDestination(
          icon: const Icon(Icons.dashboard_outlined),
          selectedIcon: const Icon(Icons.dashboard_rounded),
          label: context.tr('Dashboard'),
        ),
      if (identity.canLearn)
        NavigationDestination(
          icon: const Icon(Icons.school_outlined),
          selectedIcon: const Icon(Icons.school_rounded),
          label: context.tr('My Learning'),
        ),
      if (identity.canLearn)
        NavigationDestination(
          icon: const Icon(Icons.timeline_outlined),
          selectedIcon: const Icon(Icons.timeline),
          label: context.tr('Development'),
        ),
      if (canAccessWorkspace)
        NavigationDestination(
          icon: const Icon(Icons.workspaces_outline),
          selectedIcon: const Icon(Icons.workspaces),
          label:
              identity.canViewTeam &&
                  !identity.canManage &&
                  !canManageTraining(identity)
              ? context.tr('Team')
              : context.tr('Management'),
        ),
      NavigationDestination(
        icon: const Icon(Icons.person_outline_rounded),
        selectedIcon: const Icon(Icons.person_rounded),
        label: context.tr('Profile'),
      ),
    ];
    final path = Uri.parse(location).path;
    final destinationPath = switch (path) {
      '/notifications' => '/profile',
      _ when !canAccessWorkspace && path.startsWith('/workspace/') =>
        '/profile',
      _ when !identity.canLearn && path.startsWith('/development') =>
        '/workspace',
      _ => path,
    };
    final matched = paths.indexWhere(
      (root) => destinationPath == root || destinationPath.startsWith('$root/'),
    );
    final currentIndex = matched < 0 ? 0 : matched;

    final scheme = Theme.of(context).colorScheme;
    final size = MediaQuery.sizeOf(context);
    final useRail =
        destinations.length > 1 && size.width >= 900 && size.height >= 480;
    final largeText = MediaQuery.textScalerOf(context).scale(12) > 16;
    final compactLabels = largeText || size.width < destinations.length * 80;
    void navigate(int index) {
      if (path != paths[index]) context.go(paths[index]);
    }

    return Scaffold(
      body: useRail
          ? Row(
              children: [
                SafeArea(
                  right: false,
                  child: NavigationRail(
                    selectedIndex: currentIndex,
                    onDestinationSelected: navigate,
                    labelType: largeText
                        ? NavigationRailLabelType.selected
                        : NavigationRailLabelType.all,
                    destinations: [
                      for (final destination in destinations)
                        NavigationRailDestination(
                          icon: destination.icon,
                          selectedIcon: destination.selectedIcon,
                          label: Text(destination.label),
                        ),
                    ],
                  ),
                ),
                VerticalDivider(width: 1, color: scheme.outlineVariant),
                Expanded(child: child),
              ],
            )
          : child,
      bottomNavigationBar: destinations.length < 2 || useRail
          ? null
          : DecoratedBox(
              decoration: BoxDecoration(
                border: Border(top: BorderSide(color: scheme.outlineVariant)),
              ),
              child: NavigationBar(
                backgroundColor: scheme.surfaceContainerLow,
                elevation: 0,
                labelBehavior: compactLabels
                    ? NavigationDestinationLabelBehavior.onlyShowSelected
                    : NavigationDestinationLabelBehavior.alwaysShow,
                selectedIndex: currentIndex,
                onDestinationSelected: navigate,
                destinations: destinations,
              ),
            ),
    );
  }
}
