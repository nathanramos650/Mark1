import 'package:flet/flet.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';

/// Controlador invisível que liga page._invoke_method() ao MethodChannel
/// nativo "jarvis/native" (MainActivity.kt).
const MethodChannel _channel = MethodChannel("jarvis/native");

Widget? createJarvisNativeControl(CreateControlArgs args) {
  if (args.control.type != "JarvisNative") {
    return null;
  }
  args.backend.subscribeMethods(args.control.id, (method, arguments) async {
    final response = await _channel.invokeMethod<String>(method, arguments);
    return response;
  });
  return const SizedBox.shrink();
}
